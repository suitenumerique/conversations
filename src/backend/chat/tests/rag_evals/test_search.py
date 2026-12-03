"""Tests for the eval search backend, mocking Albert at the HTTP level."""

import json

import pytest
import respx
from httpx import Response

from chat.rag_evals.base import Question
from chat.rag_evals.search import (
    AgentQuery,
    EvalAlbertRagBackend,
    EvalCollectionMissingError,
    SearchConfig,
    retrieve,
)

# Matches the ALBERT_API_URL default in the Test settings class.
SEARCH_URL = "https://albert.api.etalab.gouv.fr/v1/search"


def _chunk(document_name, content="..."):
    return {
        "method": "semantic",
        "chunk": {"id": 1, "content": content, "metadata": {"document_name": document_name}},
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
    assert variant.label() == "hybrid-tnone-l20-raw"
    assert SearchConfig(rewrite_model="m").label() == "default-t0.6-l20-rw:m"


@respx.mock
def test_retrieve_searches_the_agent_queries_and_flags_forced_searches(question):
    """The agent's query is searched instead of the question, and a search the agent
    had to be forced into is flagged."""
    route = respx.post(SEARCH_URL).mock(
        return_value=Response(
            200,
            json={"data": [_chunk("GAUT")], "usage": {"prompt_tokens": 1, "completion_tokens": 0}},
        )
    )
    forced = Question("GAUT.Q.2", "Bonjour", "GAUT", "Usuelle", "...", "4")

    results = retrieve(
        EvalAlbertRagBackend("7", SearchConfig()),
        [question, forced],
        {
            question.id: AgentQuery("facteur d'authentification", searched=True),
            forced.id: AgentQuery("salutation", searched=False),
        },
    )

    assert [json.loads(call.request.content)["query"] for call in route.calls] == [
        "facteur d'authentification",
        "salutation",
    ]
    assert [result.agent_searched for result in results] == [True, False]


@respx.mock
def test_retrieve_scores_the_gold_passage_in_chunks_of_the_gold_guide_only(question):
    """The same text in another guide does not count, but that chunk keeps its rank."""
    text = "un deux trois quatre cinq"
    respx.post(SEARCH_URL).mock(
        return_value=Response(
            200,
            json={
                "data": [_chunk("GHYG", text), _chunk("GAUT", text)],
                "usage": {"prompt_tokens": 1, "completion_tokens": 0},
            },
        )
    )
    gold = {question.id: {tuple(text.split())}}

    backend = EvalAlbertRagBackend("7", SearchConfig())
    scored = retrieve(backend, [question], gold_passages=gold)[0]

    assert scored.passage["passage@1"] == 0.0
    assert scored.passage["passage@4"] == 1.0
    assert retrieve(backend, [question])[0].passage is None


@respx.mock
def test_retrieve_raises_clear_error_when_collection_is_gone(question):
    """A 404 from Albert points at re-indexing instead of surfacing an HTTP error."""
    respx.post(SEARCH_URL).mock(return_value=Response(404, json={"detail": "not found"}))

    with pytest.raises(EvalCollectionMissingError, match="rag-eval-index"):
        retrieve(EvalAlbertRagBackend("7", SearchConfig()), [question])
