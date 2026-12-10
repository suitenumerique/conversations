"""
HTTP-level tests for AlbertRagBackend.search / asearch.

Mocks the Albert API at the wire level (responses for requests, respx for httpx)
and exercises the real backend class. Verifies:

- Correct payload construction (with/without document_name filter)
- Empty filtered results return empty RAGWebResults (no recursive retry)
  -> regression test for the silent-fallback removal
- Non-empty results map to the right RAGWebResult shape and propagate usage
"""

import json

import httpx
import pytest
import respx
from httpx import Response

from chat.agent_rag.document_rag_backends.albert_rag_backend import AlbertRagBackend

# Matches the ALBERT_API_URL default in the Test settings class.
ALBERT_BASE_URL = "https://albert.api.etalab.gouv.fr"
SEARCH_URL = f"{ALBERT_BASE_URL}/v1/search"
ALBERT_LOGGER = "chat.agent_rag.document_rag_backends.albert_rag_backend"


def _albert_events(caplog):
    """Events logged by the Albert backend (structlog records carry a dict msg)."""
    return [r.msg["event"] for r in caplog.records if r.name == ALBERT_LOGGER]


@pytest.fixture(name="albert_backend")
def albert_backend_fixture():
    """A backend with a fixed collection, using the Test settings Albert API."""
    return AlbertRagBackend(collection_id="123")


def _empty_albert_response():
    return {"data": [], "usage": {"prompt_tokens": 1, "completion_tokens": 0}}


def _one_result_albert_response():
    return {
        "data": [
            {
                "method": "semantic",
                "chunk": {
                    "id": 1,
                    "document_id": 42,
                    "content": "snippet from doc",
                    "metadata": {"document_name": "report.pdf"},
                },
                "score": 0.9,
            }
        ],
        "usage": {"prompt_tokens": 10, "completion_tokens": 20},
    }


# Sync search


@respx.mock
def test_search_without_filter_does_not_send_metadata_filters(albert_backend):
    """No document_name -> request body has no metadata_filters key."""
    respx.post(SEARCH_URL).mock(
        return_value=httpx.Response(200, json=_one_result_albert_response())
    )

    albert_backend.search("any query")

    assert len(respx.calls) == 1
    payload = json.loads(respx.calls[0].request.content)
    assert "metadata_filters" not in payload
    assert payload["query"] == "any query"
    assert payload["collection_ids"] == [123]


@respx.mock
def test_search_payload_follows_the_search_settings(albert_backend, settings):
    """The defaults send production's threshold and count; the settings override them."""
    respx.post(SEARCH_URL).mock(
        return_value=httpx.Response(200, json=_one_result_albert_response())
    )

    albert_backend.search("any query")
    settings.RAG_SEARCH_METHOD = "hybrid"
    settings.RAG_SEARCH_SCORE_THRESHOLD = ""
    settings.RAG_SEARCH_RESULTS_COUNT = 8
    albert_backend.search("any query")

    default, overridden = (json.loads(call.request.content) for call in respx.calls)
    assert (default["score_threshold"], default["limit"]) == (0.6, 4)
    assert "method" not in default
    assert (overridden["method"], overridden["limit"]) == ("hybrid", 8)
    assert "score_threshold" not in overridden


@respx.mock
def test_search_with_filter_sends_metadata_filters(albert_backend):
    """document_name -> request body carries the metadata_filters dict."""
    respx.post(SEARCH_URL).mock(
        return_value=httpx.Response(200, json=_one_result_albert_response())
    )

    albert_backend.search("any query", document_name="report.pdf")

    payload = json.loads(respx.calls[0].request.content)
    assert payload["metadata_filters"] == {
        "key": "document_name",
        "value": "report.pdf",
        "type": "eq",
    }


@respx.mock
def test_search_with_filter_empty_returns_empty_no_recursion(albert_backend, caplog):
    """
    Filtered search returning empty must NOT recurse into an unfiltered call.
    Regression test for the silent-fallback removal.
    """
    respx.post(SEARCH_URL).mock(return_value=httpx.Response(200, json=_empty_albert_response()))

    with caplog.at_level("INFO", logger=ALBERT_LOGGER):
        results = albert_backend.search("any query", document_name="missing.pdf")

    assert results.data == []
    # Exactly one HTTP call: no recursive unfiltered retry.
    assert len(respx.calls) == 1
    # And the empty-with-filter case is announced at info level, without the
    # document name (user data).
    assert "rag_filtered_search_empty" in _albert_events(caplog)
    assert "missing.pdf" not in caplog.text


@respx.mock
def test_search_without_filter_empty_returns_empty(albert_backend, caplog):
    """Unfiltered empty result returns empty RAGWebResults; no info log."""
    respx.post(SEARCH_URL).mock(return_value=httpx.Response(200, json=_empty_albert_response()))

    with caplog.at_level("INFO", logger=ALBERT_LOGGER):
        results = albert_backend.search("any query")

    assert results.data == []
    assert len(respx.calls) == 1
    # The "returned no results" info log is only for filtered searches.
    assert "rag_filtered_search_empty" not in _albert_events(caplog)


@respx.mock
def test_search_returns_results_with_usage(albert_backend):
    """A successful search maps Albert chunks to RAGWebResult and propagates usage."""
    respx.post(SEARCH_URL).mock(
        return_value=httpx.Response(200, json=_one_result_albert_response())
    )

    results = albert_backend.search("any query")

    assert len(results.data) == 1
    assert results.data[0].url == "report.pdf"
    assert results.data[0].content == "snippet from doc"
    assert results.data[0].score == pytest.approx(0.9)
    # Kept to cite the attachment, never shown to the model.
    assert results.data[0].document_id == "42"
    assert "document_id" not in results.data[0].model_dump()
    assert results.usage.prompt_tokens == 10
    assert results.usage.completion_tokens == 20


# Async search


@pytest.mark.asyncio
@respx.mock
async def test_asearch_with_filter_empty_returns_empty_no_recursion(albert_backend, caplog):
    """Same regression check as the sync variant, on the async path."""
    route = respx.post(SEARCH_URL).mock(return_value=Response(200, json=_empty_albert_response()))

    with caplog.at_level("INFO", logger=ALBERT_LOGGER):
        results = await albert_backend.asearch("any query", document_name="missing.pdf")

    assert results.data == []
    assert route.call_count == 1  # no recursive retry
    assert "rag_filtered_search_empty" in _albert_events(caplog)
    assert "missing.pdf" not in caplog.text


@pytest.mark.asyncio
@respx.mock
async def test_asearch_with_filter_sends_metadata_filters(albert_backend):
    """Async path: metadata_filters present when document_name given."""
    route = respx.post(SEARCH_URL).mock(
        return_value=Response(200, json=_one_result_albert_response())
    )

    await albert_backend.asearch("any query", document_name="report.pdf")

    payload = json.loads(route.calls[0].request.content)
    assert payload["metadata_filters"] == {
        "key": "document_name",
        "value": "report.pdf",
        "type": "eq",
    }


@pytest.mark.asyncio
@respx.mock
async def test_asearch_returns_results_with_usage(albert_backend):
    """Async path: results map and usage propagates."""
    respx.post(SEARCH_URL).mock(return_value=Response(200, json=_one_result_albert_response()))

    results = await albert_backend.asearch("any query")

    assert len(results.data) == 1
    assert results.data[0].url == "report.pdf"
    assert results.usage.prompt_tokens == 10
