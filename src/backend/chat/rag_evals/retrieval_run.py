"""Send eval questions as is to the production search, and score the chunks it returns.

No agent and no judge: without the queries the agent rewrites on each run, two runs differ
only by the search settings.
"""

import time
from collections.abc import Callable

from django.conf import settings
from django.utils.module_loading import import_string

import httpx

from chat.agent_rag.document_rag_backends.base_rag_backend import BaseRagBackend
from chat.rag_evals.agent_run import (
    RETRIED_STATUSES,
    Search,
    is_transient,
    missing_collection_named,
    run_all,
    with_retries,
)
from chat.rag_evals.dataset import Question
from chat.rag_evals.metrics import QuestionResult
from chat.rag_evals.spans import ExpectedSpans, span_scores


def _is_transient_search(error: Exception) -> bool:
    """Also Albert's own 429 and 503. An agent run does not retry them: it would start over,
    paying its LLM calls again."""
    if isinstance(error, httpx.HTTPStatusError):
        return error.response.status_code in RETRIED_STATUSES
    return is_transient(error)


async def _search_question(
    question: Question, backend: BaseRagBackend, spans: ExpectedSpans | None
) -> QuestionResult:
    async def timed_search():
        # The latency is that of the search that succeeded, without the waits between retries.
        start = time.perf_counter()
        found = await backend.asearch(question.question, session=None)
        return found.data, (time.perf_counter() - start) * 1000

    with missing_collection_named():
        chunks, latency_ms = await with_retries(timed_search, _is_transient_search)
    search = Search(
        query=question.question,
        document_id=None,
        refs=[chunk.url for chunk in chunks],
        contents=[chunk.content for chunk in chunks],
        scores=[chunk.score for chunk in chunks],
    )
    return QuestionResult(
        question_id=question.id,
        type=question.type,
        gold_ref=question.document,
        ranked_refs=search.refs,
        first_search=len(search.refs),
        latency_ms=latency_ms,
        span=span_scores(spans, [search]) if spans else {},
    )


async def search_questions(
    questions: list[Question],
    collection_id: str,
    spans: dict[str, ExpectedSpans],
    progress: Callable[[str], None] = lambda _line: None,
) -> tuple[list[QuestionResult], dict[str, BaseException]]:
    """Search every question once: the results, and the error of each question that failed."""
    backend = import_string(settings.RAG_DOCUMENT_SEARCH_BACKEND)(collection_id)
    return await run_all(
        questions,
        lambda question: _search_question(question, backend, spans.get(question.id)),
        progress,
    )
