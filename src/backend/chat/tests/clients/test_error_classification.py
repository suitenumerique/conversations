"""Unit tests for chat.clients.error_classification."""

import httpx
import pytest

from chat.clients.error_classification import (
    resolve_llm_error_code,
    resolve_rag_error_code,
)


def _http_error(status_code: int) -> httpx.HTTPStatusError:
    """Build an httpx.HTTPStatusError whose response carries the given status code."""
    request = httpx.Request("POST", "https://albert.example.com/v1/documents")
    response = httpx.Response(status_code, request=request)
    return httpx.HTTPStatusError(f"HTTP {status_code}", request=request, response=response)


@pytest.mark.parametrize(
    "status_code, expected",
    [
        (429, "model_rate_limited"),
        (503, "model_busy"),
        (404, "model_not_found"),
        (422, "model_wrong_type"),
        (500, "model_unavailable"),
        (502, "model_unavailable"),
        (504, "model_unavailable"),
        (400, None),
        (403, None),
        (200, None),
        (None, None),
    ],
)
def test_resolve_llm_error_code(status_code, expected):
    """Every documented LLM-side mapping resolves to the expected code."""
    assert resolve_llm_error_code(status_code) == expected


@pytest.mark.parametrize(
    "body",
    [
        {"detail": "Total number of images exceeds the maximum allowed of 8."},
        {"error": {"message": "Too many images in request. Max is 8."}},
        "Too many images",
    ],
)
def test_resolve_llm_error_code_spots_too_many_images(body):
    """A 400 saying the request holds too many images gets its own code."""
    assert resolve_llm_error_code(400, body) == "model_too_many_images"


@pytest.mark.parametrize(
    "status_code, body",
    [
        (400, {"detail": "Invalid image URL."}),
        (400, None),
        (500, {"detail": "Total number of images exceeds the maximum allowed of 8."}),
    ],
)
def test_resolve_llm_error_code_keeps_other_errors_apart(status_code, body):
    """Only a client error about the image count is read as one."""
    assert resolve_llm_error_code(status_code, body) != "model_too_many_images"


@pytest.mark.parametrize(
    "exc, expected",
    [
        (_http_error(503), "rag_busy"),
        (_http_error(429), "rag_rate_limited"),
        (_http_error(500), "rag_unavailable"),
        (_http_error(502), "rag_unavailable"),
        (_http_error(504), "rag_unavailable"),
        (_http_error(404), "rag_internal_error"),
        (_http_error(403), "rag_internal_error"),
        (_http_error(422), "rag_internal_error"),
        (httpx.ConnectError("boom"), "rag_connection_error"),
        (httpx.ReadTimeout("boom"), "rag_connection_error"),
        (ValueError("local parse failed"), "rag_error"),
    ],
)
def test_resolve_rag_error_code(exc, expected):
    """Every classified branch returns the expected RAG error code."""
    assert resolve_rag_error_code(exc) == expected
