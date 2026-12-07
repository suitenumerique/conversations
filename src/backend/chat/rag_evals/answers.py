"""Judge the agent's answers, written with the real document search, then from memory.

The conversation agent answers with the production search tool on the eval
collection. A second agent, without documents, answers the same question: what
it already knows does not come from the search.
"""

import asyncio
import json
from collections.abc import Awaitable, Callable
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
from chat.rag_evals import communes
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


@dataclass(frozen=True)
class CommuneResult:  # pylint: disable=too-many-instance-attributes
    """The agent's answer to a communes question and its checks, named in `communes.SCORES`.

    `document_ids` are the attachments its searches were restricted to (None: not restricted).
    """

    question_id: str
    type: str
    answer: str
    queries: list[str]
    document_ids: list[str | None]
    scores: dict[str, bool]
    input_tokens: int
    output_tokens: int


def build_attachments(
    state: IndexState, file_names: dict[str, str]
) -> list[ChatConversationAttachment]:
    """The indexed documents as unsaved attachments, named after `file_names` (by ref)."""
    return [
        ChatConversationAttachment(file_name=name, rag_document_id=state.documents[ref])
        for ref, name in file_names.items()
        if ref in state.documents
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


async def _stream(agent: ConversationAgent, text: str, previous: Question | None = None, deps=None):
    """Run the agent with streamed LLM responses, as production does.

    Albert rejects its own unstreamed response (422) when Mistral cites sources in it.
    """

    async def consume(_ctx, events):
        async for _event in events:
            pass

    history = previous and [
        ModelRequest(parts=[UserPromptPart(previous.text)]),
        ModelResponse(parts=[TextPart(previous.expected_answer)]),
    ]
    return await with_retries(
        lambda: agent.run(text, deps=deps, message_history=history, event_stream_handler=consume)
    )


def _searches(run) -> tuple[list[dict], list[list]]:
    """The arguments of each search the agent called, and the chunks of each that returned."""
    parts = [part for message in run.all_messages() for part in message.parts]
    calls = [
        part.args_as_dict()
        for part in parts
        if isinstance(part, ToolCallPart) and part.tool_name == TOOL_NAME
    ]
    returns = [
        part.content
        for part in parts
        if isinstance(part, ToolReturnPart) and part.tool_name == TOOL_NAME
    ]
    return calls, returns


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
    run = await _stream(agent, question.text, question.previous, deps)
    calls, searches = _searches(run)
    chunks = [chunk for search in searches for chunk in search]

    asked = question.text
    if question.previous:
        asked = f"{question.previous.text}\n{question.text}"
    verdicts = {"correct": await _judge_correct(question, asked, run.output, judge)}
    usage, memory_answer = run.usage, None
    if question.type != "no_answer":
        memory_run = await _stream(memory_agent, question.text, question.previous)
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
        queries=[call["query"] for call in calls],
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
    agent = build_agent(model_hrid, documents_note=await _documents_note(attachments, model_hrid))
    memory_agent = ConversationAgent(model_hrid=model_hrid, language="fr")
    deps = _search_deps(collection_id, attachments)
    judge = _judge_model()
    return await _gather(
        questions, lambda question: _answer(question, agent, memory_agent, deps, judge)
    )


async def _gather[Q, R](
    questions: list[Q], answer: Callable[[Q], Awaitable[R]]
) -> tuple[list[R], dict[str, Exception]]:
    """Answer the questions concurrently: the results, and the error of each that failed.

    A failure does not stop the others, whose answers are already paid for.
    """
    semaphore = asyncio.Semaphore(CONCURRENCY)

    async def limited(question: Q) -> R:
        async with semaphore:
            return await answer(question)

    outcomes = await asyncio.gather(
        *(limited(question) for question in questions), return_exceptions=True
    )
    results = [outcome for outcome in outcomes if not isinstance(outcome, BaseException)]
    failures = {
        question.id: outcome
        for question, outcome in zip(questions, outcomes, strict=True)
        if isinstance(outcome, Exception)
    }
    return results, failures


async def _answer_commune(
    question: communes.CommuneQuestion, agent: ConversationAgent, deps, refs: dict[str, str]
) -> CommuneResult:
    run = await _stream(agent, question.text, deps=deps)
    calls, searches = _searches(run)
    document_ids = [call.get("document_id") for call in calls]
    return CommuneResult(
        question_id=question.id,
        type=question.type,
        answer=run.output,
        queries=[call["query"] for call in calls],
        document_ids=document_ids,
        scores=communes.score(
            question,
            run.output,
            {refs[document_id] for document_id in document_ids if document_id in refs},
            [(chunk.url, chunk.content) for search in searches for chunk in search],
        ),
        input_tokens=run.usage.input_tokens,
        output_tokens=run.usage.output_tokens,
    )


async def answer_communes(
    questions: list[communes.CommuneQuestion],
    model_hrid: str,
    collection_id: str,
    attachments: list[ChatConversationAttachment],
) -> tuple[list[CommuneResult], dict[str, Exception]]:
    """Answer and score every communes question, with no judge and no answer from memory.

    The values are invented: the model cannot know them.
    """
    agent = build_agent(model_hrid, documents_note=await _documents_note(attachments, model_hrid))
    deps = _search_deps(collection_id, attachments)
    refs = {str(attachment.id): attachment.file_name for attachment in attachments}
    return await _gather(questions, lambda question: _answer_commune(question, agent, deps, refs))


def save_answers(
    results: list[AnswerResult] | list[CommuneResult], model_hrid: str, dataset: str, extra: bool
) -> Path:
    """Write the run's answers and the judge's reasons, to check its verdicts by hand.

    Each run gets its own file, with the models and commit that produced it.
    """
    created_at = datetime.now(UTC)
    path = DATA_DIR / "answers" / model_hrid / f"{created_at:%Y%m%dT%H%M%S%fZ}.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    record = {
        "created_at": created_at.isoformat(),
        "git": git_meta(),
        "dataset": dataset,
        "model": model_hrid,
        "judge": judge_model_hrid(),
        "extra": extra,
        "results": [asdict(result) for result in results],
    }
    path.write_text(json.dumps(record, indent=2, ensure_ascii=False))
    return path
