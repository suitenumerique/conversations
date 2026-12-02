"""Query the eval collection through the production Albert search, with config overrides."""

import time
from typing import Literal, Optional
from urllib.parse import urljoin

from django.conf import settings

import httpx
from pydantic import BaseModel

from chat.agent_rag.document_rag_backends.albert_rag_backend import AlbertRagBackend
from chat.rag_evals.base import Question
from chat.rag_evals.metrics import QuestionResult


class SearchConfig(BaseModel):
    """Search parameters under test; the defaults are production's, with a wider limit.

    `method=None` sends no method, which Albert runs as semantic search.
    """

    method: Literal["semantic", "lexical", "hybrid"] | None = None
    limit: int = 20
    score_threshold: float | None = 0.6

    def label(self) -> str:
        """Short name of the config, e.g. `default-t0.6-l20`."""
        threshold = "none" if self.score_threshold is None else self.score_threshold
        return f"{self.method or 'default'}-t{threshold}-l{self.limit}"


class EvalCollectionMissingError(RuntimeError):
    """The eval collection no longer exists in Albert."""


class EvalAlbertRagBackend(AlbertRagBackend):
    """`AlbertRagBackend` whose search payload is production's plus the config overrides."""

    def __init__(self, collection_id: str, config: SearchConfig):
        super().__init__(collection_id=collection_id)
        self.config = config

    def _build_search_payload(
        self,
        query: str,
        results_count: int,
        document_name: Optional[str],
        document_id: Optional[str],
    ) -> dict:
        payload = super()._build_search_payload(query, results_count, document_name, document_id)
        if self.config.method is not None:
            payload["method"] = self.config.method
        if self.config.score_threshold is None:
            payload.pop("score_threshold", None)
        else:
            payload["score_threshold"] = self.config.score_threshold
        return payload


def retrieve(backend: EvalAlbertRagBackend, questions: list[Question]) -> list[QuestionResult]:
    """Search each question in turn, timing every call."""
    results = []
    for question in questions:
        start = time.perf_counter()
        try:
            response = backend.search(question.text, results_count=backend.config.limit)
        except httpx.HTTPStatusError as error:
            if error.response.status_code == 404:
                raise EvalCollectionMissingError(
                    "Eval collection not found, re-run make rag-eval-index"
                ) from error
            raise
        latency_ms = (time.perf_counter() - start) * 1000
        results.append(
            QuestionResult(
                question_id=question.id,
                type=question.type,
                gold_ref=question.gold_ref,
                ranked_refs=[result.url for result in response.data],
                latency_ms=latency_ms,
            )
        )
    return results


def fetch_model_ids() -> list[str]:
    """Ids of the models Albert serves, to detect embedding model changes between runs."""
    response = httpx.get(
        urljoin(settings.ALBERT_API_URL, "/v1/models"),
        headers={"Authorization": f"Bearer {settings.ALBERT_API_KEY}"},
        timeout=settings.ALBERT_API_TIMEOUT,
    )
    response.raise_for_status()
    return sorted(model["id"] for model in response.json()["data"])
