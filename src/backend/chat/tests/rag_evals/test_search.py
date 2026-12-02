"""Tests for the eval search backend, mocking Albert at the HTTP level."""

import json

import pytest
import respx
from httpx import Response

from chat.rag_evals.base import Question
from chat.rag_evals.search import (
    EvalAlbertRagBackend,
    EvalCollectionMissingError,
    SearchConfig,
    retrieve,
)

# Matches the ALBERT_API_URL default in the Test settings class.
SEARCH_URL = "https://albert.api.etalab.gouv.fr/v1/search"


def _chunk(document_name):
    return {
        "method": "semantic",
        "chunk": {"id": 1, "content": "...", "metadata": {"document_name": document_name}},
        "score": 0.8,
    }


@pytest.fixture(name="question")
def question_fixture():
    """A question whose gold guide is GAUT."""
    return Question("GAUT.Q.1", "Qu'est-ce qu'un facteur ?", "GAUT", "Usuelle", "...", "4")


@respx.mock
def test_eval_backend_sends_production_payload_plus_overrides(question):
    """Baseline payload = production with limit 20; variants set a method or drop the cutoff."""
    route = respx.post(SEARCH_URL).mock(
        return_value=Response(
            200,
            json={
                "data": [_chunk("GAUT"), _chunk("GHYG")],
                "usage": {"prompt_tokens": 1, "completion_tokens": 0},
            },
        )
    )

    result = retrieve(EvalAlbertRagBackend("7", SearchConfig()), [question])[0]

    assert json.loads(route.calls[0].request.content) == {
        "collection_ids": [7],
        "query": question.text,
        "score_threshold": 0.6,
        "limit": 20,
    }
    assert result.ranked_refs == ["GAUT", "GHYG"]
    assert result.gold_ref == "GAUT" and result.type == "Usuelle"

    variant = SearchConfig(method="hybrid", score_threshold=None)
    retrieve(EvalAlbertRagBackend("7", variant), [question])

    payload = json.loads(route.calls[1].request.content)
    assert payload["method"] == "hybrid"
    assert "score_threshold" not in payload
    assert variant.label() == "hybrid-tnone-l20"
    assert SearchConfig().label() == "default-t0.6-l20"


@respx.mock
def test_retrieve_raises_clear_error_when_collection_is_gone(question):
    """A 404 from Albert points at re-indexing instead of surfacing an HTTP error."""
    respx.post(SEARCH_URL).mock(return_value=Response(404, json={"detail": "not found"}))

    with pytest.raises(EvalCollectionMissingError, match="rag-eval-index"):
        retrieve(EvalAlbertRagBackend("7", SearchConfig()), [question])
