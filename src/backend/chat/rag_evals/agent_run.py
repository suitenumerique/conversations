"""Run the conversation agent on eval questions, as production does, and score each run.

The agent answers with the production search tool and settings on the eval collection.
Retrieval is scored on the chunks its own searches returned. An answer is judged
faithful to them, and, when the question has an expected answer, correct; a second agent
without documents then answers too: what it already knows does not come from the search.
"""

import asyncio
import json
import time
from collections.abc import Awaitable, Callable
from dataclasses import asdict, dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace

from django.conf import settings

import httpx
from pydantic_ai import RunUsage
from pydantic_ai.exceptions import ModelAPIError, ModelConnectionError, ModelHTTPError
from pydantic_ai.messages import (
    ModelResponse,
    TextPart,
    ToolCallPart,
    ToolReturnPart,
    is_retry,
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
from chat.rag_evals.dataset import Dataset, Question
from chat.rag_evals.indexing import IndexState
from chat.rag_evals.metrics import QuestionResult
from chat.rag_evals.spans import ExpectedSpans, span_scores
from chat.rag_evals.storage import git_meta
from chat.tools.descriptions import DOCUMENT_SUMMARIZE_SYSTEM_PROMPT
from chat.tools.document_search_rag import add_document_rag_search_tool

TOOL_NAME = "document_search_rag"
CONCURRENCY = 4
RETRIED_STATUSES = (429, 503)
ATTEMPTS = 5
BACKOFF_SECONDS = 5


class EvalCollectionMissingError(RuntimeError):
    """The eval collection no longer exists in Albert."""


CORRECT_RUBRIC = (
    "The output gives the key facts of the expected output that answer the question, and "
    "contradicts none of them. Wording, order and additional details do not matter."
)
FAITHFUL_RUBRIC = (
    "Every factual claim of the output is stated in, or directly derived from, the passages of "
    "the input, even if it is true in the real world. Naming a document of the input as the "
    "source is faithful. Saying that the passages do not give the information is faithful."
)


class _EvalAgent(ConversationAgent):
    """The conversation agent without the tools of its model configuration: only the
    documents, or nothing for the answer from memory, can inform it."""

    def get_tools(self) -> list:
        return []


@dataclass(frozen=True)
class Search:
    """One call of the agent to the search tool, and the chunks it got, none if it was retried:
    the document, text and Albert score of each."""

    query: str
    document_id: str | None
    refs: list[str]
    contents: list[str]
    scores: list[float]


@dataclass(frozen=True)
class QuestionRun:  # pylint: disable=too-many-instance-attributes
    """The agent's run on a question and its verdicts, the answer without documents if any.

    That answer's tokens are apart, 0 if there is none.
    """

    question_id: str
    type: str | None
    gold_ref: str | None
    answer: str
    memory_answer: str | None
    searches: list[Search]
    latency_ms: float
    verdicts: dict[str, bool]
    reasons: dict[str, str]
    input_tokens: int
    output_tokens: int
    memory_input_tokens: int
    memory_output_tokens: int


def build_agent(
    model_hrid: str, documents_note: str = ATTACHED_DOCUMENTS_NOTE
) -> ConversationAgent:
    """The conversation agent with the instructions and search tool production adds for RAG."""
    agent = _EvalAgent(model_hrid=model_hrid, language="fr")
    add_document_rag_search_tool(agent)
    agent.instructions(lambda: DOCUMENT_SUMMARIZE_SYSTEM_PROMPT)
    agent.instructions(lambda: documents_note)
    return agent


def _is_transient(error: Exception) -> bool:
    if isinstance(error, ModelHTTPError):
        return error.status_code in RETRIED_STATUSES
    return isinstance(error, ModelConnectionError | httpx.TransportError)


async def with_retries[T](call: Callable[[], Awaitable[T]]) -> T:
    """The result of `call`, retried with backoff while the LLM is rate limited or busy, or
    the LLM or Albert is unreachable."""
    for attempt in range(ATTEMPTS - 1):
        try:
            return await call()
        except (ModelAPIError, httpx.TransportError) as error:
            if not _is_transient(error):
                raise
            await asyncio.sleep(2**attempt * BACKOFF_SECONDS)
    return await call()


def _answer(run) -> str:
    """All the text the agent wrote, as the user sees it: also before its searches."""
    return "\n\n".join(
        part.content
        for message in run.all_messages()
        if isinstance(message, ModelResponse)
        for part in message.parts
        if isinstance(part, TextPart) and part.content
    )


def judge_model_hrid() -> str:
    """The model that judges the answers, as for `make eval`."""
    return settings.LLM_EVAL_JUDGE_MODEL_HRID or settings.LLM_DEFAULT_MODEL_HRID


def _judge_model():
    configuration = settings.LLM_CONFIGURATIONS[judge_model_hrid()]
    return (
        prepare_custom_model(configuration) if configuration.is_custom else configuration.model_name
    )


def build_attachments(state: IndexState) -> list[ChatConversationAttachment]:
    """The indexed documents as unsaved attachments, under their file names."""
    return [
        ChatConversationAttachment(file_name=name, rag_document_id=document_id)
        for name, document_id in state.documents.items()
    ]


async def _documents_note(
    attachments: list[ChatConversationAttachment], model_hrid: str, as_project: bool
) -> str:
    """Production's note and listing, with no document inlined: the search has to be used."""
    listing = await build_documents_listing(
        conversation_id="rag-eval",
        text_attachments=() if as_project else attachments,
        project_text_attachments=attachments if as_project else (),
        model_hrid=model_hrid,
        max_token_context=settings.LLM_CONFIGURATIONS[model_hrid].max_token_context,
        budget_ratio=0,
        security_buffer_tokens=0,
    )
    return f"{ATTACHED_DOCUMENTS_NOTE}\n\n{render_listing(listing)}"


def _document_holder(
    collection_id: str | None, attachments: list[ChatConversationAttachment]
) -> SimpleNamespace:
    """What the search tool reads of a conversation or a project with these documents."""
    queryset = SimpleNamespace(order_by=lambda *_fields: attachments)
    return SimpleNamespace(
        collection_id=collection_id,
        attachments=SimpleNamespace(filter=lambda **_filters: queryset),
    )


def _search_deps(
    collection_id: str, attachments: list[ChatConversationAttachment], as_project: bool
) -> SimpleNamespace:
    """What the search tool reads of a conversation whose documents, or those of its project,
    are the eval collection."""
    holder = _document_holder(collection_id, attachments)
    conversation = _document_holder(None, []) if as_project else holder
    conversation.project = holder if as_project else None
    return SimpleNamespace(conversation=conversation, session=None)


async def _stream(agent: ConversationAgent, text: str, deps=None):
    """Run the agent with streamed LLM responses, as production does.

    Albert rejects its own unstreamed response (422) when Mistral cites sources in it.
    """

    async def consume(_ctx, events):
        async for _event in events:
            pass

    return await with_retries(lambda: agent.run(text, deps=deps, event_stream_handler=consume))


def _searches(run) -> list[Search]:
    """Each search the agent called, in order, with the chunks it returned.

    A call without a query was rejected before searching, so it is not a search. A search
    retried by the tool (a document filter with no result) got no chunk.
    """
    parts = [part for message in run.all_messages() for part in message.parts]
    returns = {
        part.tool_call_id: [] if is_retry(part) else part.content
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
                    scores=[chunk.score for chunk in chunks],
                )
            )
    return searches


async def _judge_correct(question: Question, answer: str, judge) -> GradingOutput:
    return await with_retries(
        lambda: judge_input_output_expected(
            question.question, answer, question.expected_answer, CORRECT_RUBRIC, judge
        )
    )


@dataclass(frozen=True)
class _Verdicts:
    verdicts: dict[str, bool]
    reasons: dict[str, str]
    memory_answer: str | None = None
    memory_usage: RunUsage = field(default_factory=RunUsage)


type _Score = Callable[[Question, str, list[Search]], Awaitable[_Verdicts]]


def _judged(memory_agent: ConversationAgent, judge, documents: list[str]) -> _Score:
    """Judge the answer faithful to the chunks and the `documents` the agent was told about
    and, with an expected answer, the answer and the one from memory correct."""

    async def score(question: Question, answer: str, searches: list[Search]) -> _Verdicts:
        verdicts = {}
        memory_answer = memory_run = None
        if question.expected_answer:
            verdicts["correct"] = await _judge_correct(question, answer, judge)
            memory_run = await _stream(memory_agent, question.question)
            memory_answer = _answer(memory_run)
            verdicts["memory_correct"] = await _judge_correct(question, memory_answer, judge)
        if searches:
            inputs = {
                "question": question.question,
                "documents": documents,
                "passages": [content for search in searches for content in search.contents],
            }
            verdicts["faithful"] = await with_retries(
                lambda: judge_input_output(inputs, answer, FAITHFUL_RUBRIC, judge)
            )
        return _Verdicts(
            verdicts={name: verdict.pass_ for name, verdict in verdicts.items()},
            reasons={name: verdict.reason for name, verdict in verdicts.items()},
            memory_answer=memory_answer,
            memory_usage=memory_run.usage if memory_run else RunUsage(),
        )

    return score


async def _run_question(
    question: Question, agent: ConversationAgent, deps, score: _Score
) -> QuestionRun:
    start = time.perf_counter()
    try:
        run = await _stream(agent, question.question, deps)
    except httpx.HTTPStatusError as error:
        # Only the search calls Albert during a run: its 404 means the collection is gone.
        if error.response.status_code == 404 and error.request.url.path.endswith("/search"):
            raise EvalCollectionMissingError(
                "Eval collection not found: index the dataset again with make rag-eval-index, "
                "under another --index-name if it was indexed with another Albert key"
            ) from error
        raise
    latency_ms = (time.perf_counter() - start) * 1000
    searches = _searches(run)
    answer = _answer(run)
    scored = await score(question, answer, searches)
    return QuestionRun(
        question_id=question.id,
        type=question.type,
        gold_ref=question.document,
        answer=answer,
        memory_answer=scored.memory_answer,
        searches=searches,
        latency_ms=latency_ms,
        verdicts=scored.verdicts,
        reasons=scored.reasons,
        input_tokens=run.usage.input_tokens,
        output_tokens=run.usage.output_tokens,
        memory_input_tokens=scored.memory_usage.input_tokens,
        memory_output_tokens=scored.memory_usage.output_tokens,
    )


async def run_questions(
    questions: list[Question],
    collection_id: str,
    attachments: list[ChatConversationAttachment],
    progress: Callable[[str], None] = lambda _line: None,
    as_project: bool = False,
) -> tuple[list[QuestionRun], dict[str, BaseException]]:
    """Run and score every question: the runs, and the error of each question that failed.
    `progress` gets a line as each question ends, as "3/30 <id>: ok" or "failed".

    A failure does not stop the others, whose answers are already paid for.
    """
    model_hrid = settings.LLM_DEFAULT_MODEL_HRID
    agent = build_agent(model_hrid, await _documents_note(attachments, model_hrid, as_project))
    deps = _search_deps(collection_id, attachments, as_project)
    score = _judged(
        _EvalAgent(model_hrid=model_hrid, language="fr"),
        _judge_model(),
        [attachment.file_name for attachment in attachments],
    )
    semaphore = asyncio.Semaphore(CONCURRENCY)
    ended = 0

    async def limited(question: Question) -> QuestionRun:
        nonlocal ended
        async with semaphore:
            status = "failed"
            try:
                run = await _run_question(question, agent, deps, score)
                status = "ok"
                return run
            finally:
                ended += 1
                progress(f"{ended}/{len(questions)} {question.id}: {status}")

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


def to_question_result(run: QuestionRun, spans: ExpectedSpans | None = None) -> QuestionResult:
    """The run's retrieval as the eval scores it, its expected spans' scores, and its
    verdicts, without any text."""
    refs = [ref for search in run.searches for ref in search.refs]
    first_search = len(run.searches[0].refs) if run.searches else 0
    return QuestionResult(
        question_id=run.question_id,
        type=run.type,
        gold_ref=run.gold_ref,
        ranked_refs=refs,
        latency_ms=run.latency_ms,
        agent_searched=bool(run.searches),
        verdicts=run.verdicts,
        first_search=first_search,
        span=span_scores(spans, run.searches) if spans else {},
        input_tokens=run.input_tokens,
    )


def save_answers(runs: list[QuestionRun], dataset: Dataset, as_project: bool) -> Path:
    """Write the run's answers, the chunks each search got and the judge's reasons, to
    check its verdicts by hand.

    Each run gets its own file, with the models, `as_project` and the commit that produced it.
    """
    model_hrid = settings.LLM_DEFAULT_MODEL_HRID
    created_at = datetime.now(UTC)
    path = dataset.output_dir / "answers" / model_hrid / f"{created_at:%Y%m%dT%H%M%S%fZ}.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    results = [asdict(run) for run in runs]
    record = {
        "created_at": created_at.isoformat(),
        "git": git_meta(),
        "dataset": dataset.name,
        "model": model_hrid,
        "judge": judge_model_hrid(),
        "as_project": as_project,
        "results": results,
    }
    path.write_text(json.dumps(record, indent=2, ensure_ascii=False), encoding="utf-8")
    return path
