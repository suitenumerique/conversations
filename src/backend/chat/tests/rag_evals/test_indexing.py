"""Tests for indexing the eval corpus into Albert."""

import pytest
import respx
from httpx import HTTPStatusError, Request, Response

from chat.agent_rag.document_rag_backends.albert_rag_backend import AlbertRagBackend
from chat.rag_evals import indexing
from chat.rag_evals.anssi import Guide
from chat.rag_evals.indexing import index_corpus, load_state, parse_guides

# Matches the ALBERT_API_URL default in the Test settings class.
ALBERT_BASE_URL = "https://albert.api.etalab.gouv.fr"
GUIDE_URL = "https://cyber.gouv.fr/gaut.pdf"


def _guides_loader(tmp_path):
    return lambda backend, parsed_dir: parse_guides(
        backend, [Guide("GAUT", "Auth", GUIDE_URL)], tmp_path / "corpus", parsed_dir
    )


@respx.mock
def test_index_corpus_parses_uploads_and_records_state(tmp_path, monkeypatch, settings):
    """Each guide is downloaded, parsed and stored under its ref after retrying a busy Albert,
    and the state is saved once. Indexing again reuses the parsed guides of the same parser."""
    monkeypatch.setattr(indexing, "DATA_DIR", tmp_path)
    settings.RAG_STORE_MAX_ATTEMPTS = 2
    settings.RAG_STORE_RETRY_DELAY_SECONDS = 0
    parsed = []

    def parse(_self, name, _content_type, _content):
        parsed.append(name)
        if len(parsed) == 1:
            ocr = Request("POST", f"{ALBERT_BASE_URL}/v1/ocr")
            raise HTTPStatusError("busy", request=ocr, response=Response(503, request=ocr))
        return f"# {name}"

    monkeypatch.setattr(AlbertRagBackend, "parse_document", parse)
    respx.get(GUIDE_URL).mock(return_value=Response(200, content=b"%PDF-1.7"))
    respx.post(f"{ALBERT_BASE_URL}/v1/collections").mock(return_value=Response(200, json={"id": 7}))
    store = respx.post(f"{ALBERT_BASE_URL}/v1/documents").mock(
        side_effect=[Response(503)] + [Response(200, json={"id": 70})] * 3
    )
    respx.get(f"{ALBERT_BASE_URL}/v1/models").mock(
        return_value=Response(200, json={"data": [{"id": "bge-m3"}]})
    )

    state = index_corpus("default", _guides_loader(tmp_path), "AlbertParser")

    assert state.collection_id == "7"
    assert state.documents == {"GAUT": "70"}
    assert state.albert_models == ["bge-m3"]
    assert state.parser == "AlbertParser"
    assert b'"document_name": "GAUT"' in store.calls[0].request.content
    assert (tmp_path / "corpus" / "GAUT.pdf").read_bytes() == b"%PDF-1.7"
    assert (tmp_path / "parsed" / "default" / "GAUT.md").read_text() == "# GAUT.pdf"
    assert load_state("default") == state
    with pytest.raises(FileExistsError, match="index-name"):
        index_corpus("default", dict, "AlbertParser")

    (tmp_path / "state" / "default.json").unlink()
    index_corpus("default", _guides_loader(tmp_path), "AlbertParser")
    (tmp_path / "state" / "default.json").unlink()
    index_corpus("default", _guides_loader(tmp_path), "AdaptivePdfParser")
    assert parsed == ["GAUT.pdf"] * 3
    assert store.call_count == 4


@pytest.mark.parametrize(
    ("guide_response", "parse_error"),
    [
        (Response(200, content=b"<!DOCTYPE html><html>"), None),
        (Response(404), None),
        (Response(200, content=b"%PDF-1.7"), RuntimeError("unreadable PDF")),
    ],
)
@respx.mock
def test_index_corpus_fails_before_creating_the_collection(
    tmp_path, monkeypatch, guide_response, parse_error
):
    """A moved, missing or unparsable guide fails the run without leaving a collection behind."""
    monkeypatch.setattr(indexing, "DATA_DIR", tmp_path)

    def parse(self, name, content_type, content):
        raise parse_error

    monkeypatch.setattr(AlbertRagBackend, "parse_document", parse)
    respx.get(GUIDE_URL).mock(return_value=guide_response)
    create = respx.post(f"{ALBERT_BASE_URL}/v1/collections")

    with pytest.raises((ValueError, RuntimeError), match="GAUT|unreadable"):
        index_corpus("default", _guides_loader(tmp_path), "AlbertParser")

    assert not create.called
    if parse_error is None:
        assert not (tmp_path / "corpus" / "GAUT.pdf").exists()


@respx.mock
def test_index_corpus_resumes_in_the_collection_of_a_failed_run(tmp_path, monkeypatch):
    """A document that cannot be stored, even the first one, keeps the collection and the
    documents already stored, and indexing again stores only the missing ones."""
    monkeypatch.setattr(indexing, "DATA_DIR", tmp_path)
    respx.get(f"{ALBERT_BASE_URL}/v1/models").mock(return_value=Response(200, json={"data": []}))
    create = respx.post(f"{ALBERT_BASE_URL}/v1/collections").mock(
        return_value=Response(200, json={"id": 7})
    )
    store = respx.post(f"{ALBERT_BASE_URL}/v1/documents").mock(
        side_effect=[
            Response(400),
            Response(200, json={"id": 70}),
            Response(400),
            Response(200, json={"id": 71}),
        ]
    )
    delete = respx.delete(f"{ALBERT_BASE_URL}/v1/collections/7")
    documents = {"GAUT": "# Auth", "GSNC": "# Network"}

    for _ in range(2):
        with pytest.raises(HTTPStatusError):
            index_corpus("default", lambda _backend, _parsed_dir: documents, "AlbertParser")
    with pytest.raises(FileNotFoundError):
        load_state("default")
    with pytest.raises(ValueError, match="AdaptivePdfParser"):
        index_corpus("default", lambda _backend, _parsed_dir: documents, "AdaptivePdfParser")

    state = index_corpus("default", lambda _backend, _parsed_dir: documents, "AlbertParser")

    assert state.collection_id == "7"
    assert state.documents == {"GAUT": "70", "GSNC": "71"}
    assert b'"document_name": "GSNC"' in store.calls[3].request.content
    assert create.call_count == 1
    assert not delete.called
    assert list((tmp_path / "state").iterdir()) == [tmp_path / "state" / "default.json"]
