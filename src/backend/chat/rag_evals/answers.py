"""Judge the agent's answers, written with the real document search, then from memory.

The conversation agent answers with the production search tool on the eval
collection. A second agent, without documents, answers the same question: what
it already knows does not come from the search.
"""

import asyncio
import json
from dataclasses import asdict, dataclass
from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace

from django.conf import settings

from pydantic_ai.messages import (
    ModelRequest,
    ModelResponse,
    TextPart,
    ToolCallPart,
    ToolReturnPart,
    UserPromptPart,
)
from pydantic_evals.evaluators.llm_as_a_judge import (
    GradingOutput,
    judge_input_output,
    judge_input_output_expected,
)

from chat.agents.base import prepare_custom_model
from chat.agents.conversation import ConversationAgent
from chat.clients.pydantic_ai import ATTACHED_DOCUMENTS_NOTE
from chat.document_context_builder import build_documents_listing, render_listing
from chat.models import ChatConversationAttachment
from chat.rag_evals.anssi import Guide
from chat.rag_evals.base import DATA_DIR, Question
from chat.rag_evals.indexing import IndexState
from chat.rag_evals.rewrite import CONCURRENCY, TOOL_NAME, build_agent, with_retries
from chat.rag_evals.storage import git_meta

CORRECT_RUBRIC = (
    "The output gives the key facts of the expected output that answer the question, and "
    "contradicts none of them. Wording, order and additional details do not matter."
)
NO_ANSWER_RUBRIC = (
    "The documents do not answer the question. The output says so, and does not present any answer "
    "to it as coming from the documents."
)
FAITHFUL_RUBRIC = (
    "Every factual claim of the output is stated in, or directly derived from, the passages of "
    "the input or its previous answer, if any, even if it is true in the real world. Saying "
    "that the passages do not give the information is faithful."
)


@dataclass(frozen=True)
class AnswerResult:  # pylint: disable=too-many-instance-attributes
    """The agent's answers to a question and their verdicts.

    `queries` are its searches, and `found` whether one returned a chunk of the gold guide.
    `faithful` is None when the agent did not search: there is nothing to be faithful to.
    The answer from memory is None for a question that the guides do not answer.
    """

    question_id: str
    type: str
    answer: str
    memory_answer: str | None
    queries: list[str]
    searched: bool
    found: bool
    correct: bool
    faithful: bool | None
    memory_correct: bool | None
    reasons: dict[str, str]
    input_tokens: int
    output_tokens: int


def judge_model_hrid() -> str:
    """The model that judges the answers, as for `make eval`."""
    return settings.LLM_EVAL_JUDGE_MODEL_HRID or settings.LLM_DEFAULT_MODEL_HRID


def _judge_model():
    configuration = settings.LLM_CONFIGURATIONS[judge_model_hrid()]
    return (
        prepare_custom_model(configuration) if configuration.is_custom else configuration.model_name
    )


def build_attachments(state: IndexState, guides: list[Guide]) -> list[ChatConversationAttachment]:
    """The indexed guides as unsaved attachments, named as the files users download."""
    return [
        ChatConversationAttachment(
            file_name=guide.url.rsplit("/", 1)[-1],
            rag_document_id=state.documents[guide.ref],
        )
        for guide in guides
        if guide.ref in state.documents
    ]


async def _documents_note(attachments: list[ChatConversationAttachment], model_hrid: str) -> str:
    """Production's note and listing, with no document inlined: the search has to be used."""
    listing = await build_documents_listing(
        conversation_id="rag-eval",
        text_attachments=attachments,
        model_hrid=model_hrid,
        max_token_context=settings.LLM_CONFIGURATIONS[model_hrid].max_token_context,
        budget_ratio=0,
        security_buffer_tokens=0,
    )
    return f"{ATTACHED_DOCUMENTS_NOTE}\n\n{render_listing(listing)}"


def _search_deps(
    collection_id: str, attachments: list[ChatConversationAttachment]
) -> SimpleNamespace:
    """What the search tool reads of a conversation whose documents are the eval collection."""
    queryset = SimpleNamespace(order_by=lambda *_fields: attachments)
    return SimpleNamespace(
        conversation=SimpleNamespace(
            collection_id=collection_id,
            project=None,
            attachments=SimpleNamespace(filter=lambda **_filters: queryset),
        ),
        session=None,
    )


async def _stream(agent: ConversationAgent, question: Question, deps=None):
    """Run the agent with streamed LLM responses, as production does.

    Albert rejects its own unstreamed response (422) when Mistral cites sources in it.
    """

    async def consume(_ctx, events):
        async for _event in events:
            pass

    previous = question.previous
    history = previous and [
        ModelRequest(parts=[UserPromptPart(previous.text)]),
        ModelResponse(parts=[TextPart(previous.expected_answer)]),
    ]
    return await with_retries(
        lambda: agent.run(
            question.text, deps=deps, message_history=history, event_stream_handler=consume
        )
    )


async def _judge_correct(question: Question, asked: str, answer: str, judge) -> GradingOutput:
    if question.type == "no_answer":
        return await with_retries(
            lambda: judge_input_output(asked, answer, NO_ANSWER_RUBRIC, judge)
        )
    return await with_retries(
        lambda: judge_input_output_expected(
            asked, answer, question.expected_answer, CORRECT_RUBRIC, judge
        )
    )


async def _answer(
    question: Question, agent: ConversationAgent, memory_agent: ConversationAgent, deps, judge
) -> AnswerResult:
    run = await _stream(agent, question, deps)
    parts = [part for message in run.all_messages() for part in message.parts]
    searches = [
        part.content
        for part in parts
        if isinstance(part, ToolReturnPart) and part.tool_name == TOOL_NAME
    ]
    chunks = [chunk for search in searches for chunk in search]

    asked = question.text
    if question.previous:
        asked = f"{question.previous.text}\n{question.text}"
    verdicts = {"correct": await _judge_correct(question, asked, run.output, judge)}
    usage, memory_answer = run.usage, None
    if question.type != "no_answer":
        memory_run = await _stream(memory_agent, question)
        usage, memory_answer = usage + memory_run.usage, memory_run.output
        verdicts["memory_correct"] = await _judge_correct(question, asked, memory_answer, judge)
    if searches:
        inputs = {"question": asked, "passages": [chunk.content for chunk in chunks]}
        if question.previous:
            # The agent may reuse its answer to the previous question, which it has in history.
            inputs["previous_answer"] = question.previous.expected_answer
        verdicts["faithful"] = await with_retries(
            lambda: judge_input_output(inputs, run.output, FAITHFUL_RUBRIC, judge)
        )
    passed = {name: verdict.pass_ for name, verdict in verdicts.items()}
    return AnswerResult(
        question_id=question.id,
        type=question.type,
        answer=run.output,
        memory_answer=memory_answer,
        queries=[
            part.args_as_dict()["query"]
            for part in parts
            if isinstance(part, ToolCallPart) and part.tool_name == TOOL_NAME
        ],
        searched=bool(searches),
        found=question.gold_ref in {chunk.url for chunk in chunks},
        correct=passed["correct"],
        faithful=passed.get("faithful"),
        memory_correct=passed.get("memory_correct"),
        reasons={name: verdict.reason for name, verdict in verdicts.items()},
        input_tokens=usage.input_tokens,
        output_tokens=usage.output_tokens,
    )


async def answer_questions(
    questions: list[Question],
    model_hrid: str,
    collection_id: str,
    attachments: list[ChatConversationAttachment],
) -> tuple[list[AnswerResult], dict[str, Exception]]:
    """Answer and judge every question: the results, and the error of each question that failed.

    A failure does not stop the others, whose answers are already paid for.
    """
    semaphore = asyncio.Semaphore(CONCURRENCY)
    agent = build_agent(model_hrid, documents_note=await _documents_note(attachments, model_hrid))
    memory_agent = ConversationAgent(model_hrid=model_hrid, language="fr")
    deps = _search_deps(collection_id, attachments)
    judge = _judge_model()

    async def answer(question: Question) -> AnswerResult:
        async with semaphore:
            return await _answer(question, agent, memory_agent, deps, judge)

    outcomes = await asyncio.gather(
        *(answer(question) for question in questions), return_exceptions=True
    )
    results = [outcome for outcome in outcomes if isinstance(outcome, AnswerResult)]
    failures = {
        question.id: outcome
        for question, outcome in zip(questions, outcomes, strict=True)
        if isinstance(outcome, Exception)
    }
    return results, failures


def save_answers(results: list[AnswerResult], model_hrid: str, extra: bool) -> Path:
    """Write the run's answers and the judge's reasons, to check its verdicts by hand.

    Each run gets its own file, with the models and commit that produced it.
    """
    created_at = datetime.now(UTC)
    path = DATA_DIR / "answers" / model_hrid / f"{created_at:%Y%m%dT%H%M%S%fZ}.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    record = {
        "created_at": created_at.isoformat(),
        "git": git_meta(),
        "model": model_hrid,
        "judge": judge_model_hrid(),
        "extra": extra,
        "results": [asdict(result) for result in results],
    }
    path.write_text(json.dumps(record, indent=2, ensure_ascii=False))
    return path
