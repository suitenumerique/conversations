"""Run the conversation agent on eval questions, as production does, and score each run.

The agent answers with the production search tool and settings on the eval collection.
Retrieval is scored on the chunks its own searches returned. The answer is judged for
`anssi`, checked for `communes`, and not scored for `service-public`, which has no
expected answer. For `anssi`, a second agent without documents answers too: what it
already knows does not come from the search.
"""

import asyncio
import json
import time
from collections.abc import Awaitable, Callable
from dataclasses import asdict, dataclass
from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace

from django.conf import settings

import httpx
from pydantic_ai.exceptions import ModelHTTPError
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
from chat.rag_evals.metrics import QuestionResult
from chat.rag_evals.passages import Passage, passage_recalls
from chat.rag_evals.search import EvalCollectionMissingError
from chat.rag_evals.storage import git_meta
from chat.tools.descriptions import DOCUMENT_SUMMARIZE_SYSTEM_PROMPT
from chat.tools.document_search_rag import add_document_rag_search_tool

TOOL_NAME = "document_search_rag"
CONCURRENCY = 4
RETRIED_STATUSES = (429, 503)
ATTEMPTS = 5
BACKOFF_SECONDS = 5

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

type AnyQuestion = Question | communes.CommuneQuestion


@dataclass(frozen=True)
class Search:
    """One call of the agent to the search tool, and the chunks it got, none if it was retried."""

    query: str
    document_id: str | None
    refs: list[str]
    contents: list[str]


@dataclass(frozen=True)
class QuestionRun:  # pylint: disable=too-many-instance-attributes
    """The agent's run on a question and its verdicts.

    `gold_ref` is empty when the question has no single gold document. A verdict is None
    when it does not apply, such as faithfulness when the agent did not search. The answer
    from memory is None when there is none to compare with.
    """

    question_id: str
    type: str
    gold_ref: str
    answer: str
    memory_answer: str | None
    searches: list[Search]
    latency_ms: float
    verdicts: dict[str, bool | None]
    reasons: dict[str, str]
    input_tokens: int
    output_tokens: int


def build_agent(
    model_hrid: str, documents_note: str = ATTACHED_DOCUMENTS_NOTE
) -> ConversationAgent:
    """The conversation agent with the instructions and search tool production adds for RAG."""
    agent = ConversationAgent(model_hrid=model_hrid, language="fr")
    add_document_rag_search_tool(agent)
    agent.instructions(lambda: DOCUMENT_SUMMARIZE_SYSTEM_PROMPT)
    agent.instructions(lambda: documents_note)
    return agent


async def with_retries[T](call: Callable[[], Awaitable[T]]) -> T:
    """The result of `call`, retried with backoff while the LLM is rate limited or busy."""
    for attempt in range(ATTEMPTS - 1):
        try:
            return await call()
        except ModelHTTPError as error:
            if error.status_code not in RETRIED_STATUSES:
                raise
            await asyncio.sleep(2**attempt * BACKOFF_SECONDS)
    return await call()


def judge_model_hrid() -> str:
    """The model that judges the answers, as for `make eval`."""
    return settings.LLM_EVAL_JUDGE_MODEL_HRID or settings.LLM_DEFAULT_MODEL_HRID


def _judge_model():
    configuration = settings.LLM_CONFIGURATIONS[judge_model_hrid()]
    return (
        prepare_custom_model(configuration) if configuration.is_custom else configuration.model_name
    )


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


def _searches(run) -> list[Search]:
    """Each search the agent called, in order, with the chunks it returned.

    A call without a query was rejected before searching, so it is not a search.
    """
    parts = [part for message in run.all_messages() for part in message.parts]
    returns = {
        part.tool_call_id: part.content
        for part in parts
        if isinstance(part, ToolReturnPart) and part.tool_name == TOOL_NAME
    }
    searches = []
    for part in parts:
        if isinstance(part, ToolCallPart) and part.tool_name == TOOL_NAME:
            arguments = part.args_as_dict()
            if not isinstance(arguments.get("query"), str):
                continue
            chunks = returns.get(part.tool_call_id, [])
            searches.append(
                Search(
                    query=arguments["query"],
                    document_id=arguments.get("document_id"),
                    refs=[chunk.url for chunk in chunks],
                    contents=[chunk.content for chunk in chunks],
                )
            )
    return searches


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


@dataclass(frozen=True)
class _Verdicts:
    verdicts: dict[str, bool | None]
    reasons: dict[str, str]
    memory_answer: str | None = None
    memory_usage: object = None


type _Score = Callable[[AnyQuestion, object, list[Search]], Awaitable[_Verdicts]]


def _judged(memory_agent: ConversationAgent, judge) -> _Score:
    """Judge the answer correct and faithful to the chunks, and the one from memory correct."""

    async def score(question: Question, run, searches: list[Search]) -> _Verdicts:
        asked = question.text
        if question.previous:
            asked = f"{question.previous.text}\n{question.text}"
        verdicts = {"correct": await _judge_correct(question, asked, run.output, judge)}
        memory_answer = memory_usage = None
        if question.type != "no_answer":
            memory_run = await _stream(memory_agent, question.text, question.previous)
            memory_answer, memory_usage = memory_run.output, memory_run.usage
            verdicts["memory_correct"] = await _judge_correct(question, asked, memory_answer, judge)
        if searches:
            inputs = {
                "question": asked,
                "passages": [content for search in searches for content in search.contents],
            }
            if question.previous:
                # The agent may reuse its answer to the previous question, which it has in history.
                inputs["previous_answer"] = question.previous.expected_answer
            verdicts["faithful"] = await with_retries(
                lambda: judge_input_output(inputs, run.output, FAITHFUL_RUBRIC, judge)
            )
        return _Verdicts(
            verdicts={name: verdict.pass_ for name, verdict in verdicts.items()},
            reasons={name: verdict.reason for name, verdict in verdicts.items()},
            memory_answer=memory_answer,
            memory_usage=memory_usage,
        )

    return score


def _checked(attachments: list[ChatConversationAttachment]) -> _Score:
    """Check the answer on the communes question type's scores: the values are invented."""
    refs = {str(attachment.id): attachment.file_name for attachment in attachments}

    async def score(question: communes.CommuneQuestion, run, searches: list[Search]) -> _Verdicts:
        scoped = {refs[s.document_id] for s in searches if s.document_id in refs}
        chunks = [chunk for s in searches for chunk in zip(s.refs, s.contents, strict=True)]
        return _Verdicts(verdicts=communes.score(question, run.output, scoped, chunks), reasons={})

    return score


async def _not_scored(_question, _run, _searches) -> _Verdicts:
    return _Verdicts(verdicts={}, reasons={})


async def _run_question(
    question: AnyQuestion, agent: ConversationAgent, deps, score: _Score
) -> QuestionRun:
    start = time.perf_counter()
    try:
        run = await _stream(agent, question.text, getattr(question, "previous", None), deps)
    except httpx.HTTPStatusError as error:
        if error.response.status_code == 404:
            raise EvalCollectionMissingError(
                "Eval collection not found, re-run make rag-eval-index"
            ) from error
        raise
    latency_ms = (time.perf_counter() - start) * 1000
    searches = _searches(run)
    scored = await score(question, run, searches)
    usage = run.usage + scored.memory_usage if scored.memory_usage else run.usage
    return QuestionRun(
        question_id=question.id,
        type=question.type,
        # Communes questions are scored on their own checks, retrieval included.
        gold_ref=getattr(question, "gold_ref", ""),
        answer=run.output,
        memory_answer=scored.memory_answer,
        searches=searches,
        latency_ms=latency_ms,
        verdicts=scored.verdicts,
        reasons=scored.reasons,
        input_tokens=usage.input_tokens,
        output_tokens=usage.output_tokens,
    )


async def run_questions(
    dataset: str,
    questions: list[AnyQuestion],
    collection_id: str,
    attachments: list[ChatConversationAttachment],
) -> tuple[list[QuestionRun], dict[str, BaseException]]:
    """Run and score every question: the runs, and the error of each question that failed.

    A failure does not stop the others, whose answers are already paid for.
    """
    model_hrid = settings.LLM_DEFAULT_MODEL_HRID
    agent = build_agent(model_hrid, await _documents_note(attachments, model_hrid))
    deps = _search_deps(collection_id, attachments)
    if dataset == "anssi":
        score = _judged(ConversationAgent(model_hrid=model_hrid, language="fr"), _judge_model())
    elif dataset == "communes":
        score = _checked(attachments)
    else:
        score = _not_scored
    semaphore = asyncio.Semaphore(CONCURRENCY)

    async def limited(question: AnyQuestion) -> QuestionRun:
        async with semaphore:
            return await _run_question(question, agent, deps, score)

    outcomes = await asyncio.gather(
        *(limited(question) for question in questions), return_exceptions=True
    )
    runs = [outcome for outcome in outcomes if not isinstance(outcome, BaseException)]
    # Cancelled questions too, which are not an Exception: the run lacks them.
    failures = {
        question.id: outcome
        for question, outcome in zip(questions, outcomes, strict=True)
        if isinstance(outcome, BaseException)
    }
    return runs, failures


def to_question_result(run: QuestionRun, passage: Passage | None) -> QuestionResult:
    """The run's retrieval as the eval scores it, and its verdicts, without any text."""
    refs = [ref for search in run.searches for ref in search.refs]
    contents = [content for search in run.searches for content in search.contents]
    # Chunks of other documents are blanked rather than dropped, to keep the ranks.
    gold_chunks = [c if r == run.gold_ref else "" for r, c in zip(refs, contents, strict=True)]
    first_search = len(run.searches[0].refs) if run.searches else 0
    return QuestionResult(
        question_id=run.question_id,
        type=run.type,
        gold_ref=run.gold_ref,
        ranked_refs=refs,
        latency_ms=run.latency_ms,
        agent_searched=bool(run.searches),
        passage=passage_recalls(passage, gold_chunks, first_search) if passage else None,
        verdicts=run.verdicts,
        first_search=first_search,
    )


def save_answers(runs: list[QuestionRun], dataset: str) -> Path:
    """Write the run's answers and the judge's reasons, to check its verdicts by hand.

    Each run gets its own file, with the models and commit that produced it. Chunk texts
    are left out: the queries and refs show what the agent searched and got.
    """
    model_hrid = settings.LLM_DEFAULT_MODEL_HRID
    created_at = datetime.now(UTC)
    path = DATA_DIR / "answers" / model_hrid / f"{created_at:%Y%m%dT%H%M%S%fZ}.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    results = [
        asdict(run)
        | {
            "searches": [
                {"query": s.query, "document_id": s.document_id, "refs": s.refs}
                for s in run.searches
            ]
        }
        for run in runs
    ]
    record = {
        "created_at": created_at.isoformat(),
        "git": git_meta(),
        "dataset": dataset,
        "model": model_hrid,
        "judge": judge_model_hrid(),
        "results": results,
    }
    path.write_text(json.dumps(record, indent=2, ensure_ascii=False))
    return path
