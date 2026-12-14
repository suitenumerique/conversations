"""Tests for indexing a RAG eval dataset into Albert."""

import hashlib
from io import StringIO
from unittest.mock import ANY

from django.core.management import CommandError, call_command

import pytest
import respx
from httpx import HTTPStatusError, Request, Response

from chat.agent_rag.document_converter.parser import AlbertParser
from chat.agent_rag.document_rag_backends.albert_rag_backend import AlbertRagBackend
from chat.rag_evals.dataset import load_dataset
from chat.rag_evals.indexing import index_dataset, load_state

# Matches the ALBERT_API_URL default in the Test settings class.
ALBERT_BASE_URL = "https://albert.api.etalab.gouv.fr"
ALBERT_PARSER = "chat.agent_rag.document_converter.parser.AlbertParser"
OTHER_PARSER = f"{__name__}.OtherParser"


class OtherParser(AlbertParser):
    """Another parser, as a parser change, that needs no OCR configuration."""


def _dataset(path, documents: dict[str, bytes]):
    """A dataset folder holding `documents` and no question."""
    (path / "documents").mkdir()
    for name, content in documents.items():
        (path / "documents" / name).write_bytes(content)
    (path / "dataset.json").write_text('{"format_version": 1, "name": "mine"}')
    (path / "questions.jsonl").write_text("")
    return path


def _mock_albert(store_responses, size=2):
    """Albert, whose collection 7 holds `size` documents once indexed."""
    respx.get(f"{ALBERT_BASE_URL}/v1/collections/7").mock(
        return_value=Response(200, json={"id": 7, "documents": size})
    )
    respx.get(f"{ALBERT_BASE_URL}/v1/models").mock(
        return_value=Response(200, json={"data": [{"id": "bge-m3"}]})
    )
    create = respx.post(f"{ALBERT_BASE_URL}/v1/collections").mock(
        return_value=Response(200, json={"id": 7})
    )
    store = respx.post(f"{ALBERT_BASE_URL}/v1/documents").mock(side_effect=store_responses)
    return create, store


@respx.mock
def test_every_document_is_parsed_and_stored_under_its_file_name(tmp_path, monkeypatch, settings):
    """Documents no question uses are indexed too, hidden files are not. Albert being busy is
    retried, the parsed Markdown is cached in output/ and reused under the same parser
    while its digest shows the document is unchanged."""
    settings.RAG_STORE_MAX_ATTEMPTS = 2
    settings.RAG_STORE_RETRY_DELAY_SECONDS = 0
    settings.RAG_DOCUMENT_PARSER = ALBERT_PARSER
    path = _dataset(tmp_path, {"a.md": b"# A", "b.pdf": b"%PDF-1.7", ".DS_Store": b"\0"})
    parsed = []

    def parse(_self, name, content_type, _content):
        parsed.append((name, content_type))
        if len(parsed) == 1:
            ocr = Request("POST", f"{ALBERT_BASE_URL}/v1/ocr")
            raise HTTPStatusError("busy", request=ocr, response=Response(503, request=ocr))
        return f"# {name}"

    monkeypatch.setattr(AlbertRagBackend, "parse_document", parse)
    _, store = _mock_albert([Response(503)] + [Response(200, json={"id": 70})] * 8)
    out = StringIO()

    call_command("rag_eval_index", "--dataset", str(path), stdout=out)

    dataset = load_dataset(path)
    state = load_state(dataset, "mine")
    assert "Indexed 2 documents into collection 7" in out.getvalue()
    assert (state.documents, state.parser, state.albert_models) == (
        {"a.md": "70", "b.pdf": "70"},
        ALBERT_PARSER,
        ["bge-m3"],
    )
    assert state.digests == {"a.md": hashlib.sha256(b"# A").hexdigest(), "b.pdf": ANY}
    assert parsed == [("a.md", "text/markdown")] * 2 + [("b.pdf", "application/pdf")]
    assert b'"document_name": "a.md"' in store.calls[0].request.content
    assert (path / "output" / "parsed" / "mine" / "b.pdf.md").read_text() == "# b.pdf"
    with pytest.raises(CommandError, match="index-name"):
        call_command("rag_eval_index", "--dataset", str(path), stdout=StringIO())

    state_path = path / "output" / "state" / "mine.json"
    state_path.unlink()
    # A cache without a digest may come from another version of the document.
    (path / "output" / "parsed" / "mine" / "a.md.sha256").unlink()
    index_dataset(dataset, "mine")
    state_path.unlink()
    (path / "documents" / "a.md").write_bytes(b"# A, edited")
    index_dataset(dataset, "mine")
    state_path.unlink()
    settings.RAG_DOCUMENT_PARSER = OTHER_PARSER
    index_dataset(dataset, "mine")
    assert parsed[3:] == [("a.md", "text/markdown")] * 3 + [("b.pdf", "application/pdf")]


def test_an_index_name_must_be_a_plain_file_name(tmp_path):
    """A name with a path could point the parse cache, which is deleted, at the documents."""
    path = _dataset(tmp_path, {"a.md": b"# A"})

    with pytest.raises(CommandError, match="plain file name"):
        call_command("rag_eval_index", "--dataset", str(path), "--index-name", "../../documents")

    assert (path / "documents" / "a.md").exists()


@respx.mock
def test_an_unparsable_document_fails_before_creating_the_collection(tmp_path, monkeypatch):
    """Nothing is left in Albert when a document cannot be parsed."""

    def parse(_self, _name, _content_type, _content):
        raise RuntimeError("unreadable PDF")

    monkeypatch.setattr(AlbertRagBackend, "parse_document", parse)
    create, _ = _mock_albert([])

    with pytest.raises(RuntimeError, match="unreadable"):
        index_dataset(load_dataset(_dataset(tmp_path, {"a.pdf": b"%PDF"})), "mine")

    assert not create.called


@respx.mock
def test_indexing_resumes_in_the_collection_of_a_failed_run(tmp_path, monkeypatch, settings):
    """A document that cannot be stored, even the first one, keeps the collection and the
    documents already stored, and indexing again stores only the missing ones. Resuming
    under another parser, or after a stored document changed, is refused."""
    settings.RAG_DOCUMENT_PARSER = ALBERT_PARSER
    monkeypatch.setattr(
        AlbertRagBackend, "parse_document", lambda _self, name, _type, _content: f"# {name}"
    )
    create, store = _mock_albert(
        [
            Response(400),
            Response(200, json={"id": 70}),
            Response(400),
            Response(200, json={"id": 71}),
        ]
    )
    dataset = load_dataset(_dataset(tmp_path, {"a.md": b"# A", "b.md": b"# B"}))

    for _ in range(2):
        with pytest.raises(HTTPStatusError):
            index_dataset(dataset, "mine")
    with pytest.raises(FileNotFoundError):
        load_state(dataset, "mine")
    settings.RAG_DOCUMENT_PARSER = OTHER_PARSER
    with pytest.raises(ValueError, match="OtherParser"):
        index_dataset(dataset, "mine")
    settings.RAG_DOCUMENT_PARSER = ALBERT_PARSER
    (dataset.documents_dir / "a.md").write_bytes(b"# A, edited")
    with pytest.raises(ValueError, match="a.md changed since"):
        index_dataset(dataset, "mine")
    (dataset.documents_dir / "a.md").write_bytes(b"# A")

    state = index_dataset(dataset, "mine")

    assert (state.collection_id, state.documents) == ("7", {"a.md": "70", "b.md": "71"})
    assert sorted(state.digests) == ["a.md", "b.md"]
    assert b'"document_name": "b.md"' in store.calls[3].request.content
    assert create.call_count == 1
    assert [p.name for p in (tmp_path / "output" / "state").iterdir()] == ["mine.json"]


@respx.mock
def test_a_document_stored_twice_fails_the_indexing(tmp_path, monkeypatch):
    """An upload Albert stored but answered too late is stored again by the retry: its
    chunks would count twice in every run."""
    monkeypatch.setattr(
        AlbertRagBackend, "parse_document", lambda _self, name, _type, _content: f"# {name}"
    )
    _mock_albert([Response(200, json={"id": 70})] * 2, size=3)
    path = _dataset(tmp_path, {"a.md": b"# A", "b.md": b"# B"})

    with pytest.raises(CommandError, match="holds 3 documents, not 2"):
        call_command("rag_eval_index", "--dataset", str(path), stdout=StringIO())

    assert not (path / "output" / "state" / "mine.json").exists()


@respx.mock
def test_an_index_name_cannot_take_the_partial_state_of_another(tmp_path, monkeypatch):
    """`trial.partial` is a name of its own, not the unfinished indexing of `trial`."""
    monkeypatch.setattr(
        AlbertRagBackend, "parse_document", lambda _self, name, _type, _content: f"# {name}"
    )
    create, _ = _mock_albert([Response(200, json={"id": 70})] * 4)
    dataset = load_dataset(_dataset(tmp_path, {"a.md": b"# A", "b.md": b"# B"}))

    index_dataset(dataset, "trial.partial")
    index_dataset(dataset, "trial")

    assert create.call_count == 2
    assert load_state(dataset, "trial.partial").documents == {"a.md": "70", "b.md": "70"}
