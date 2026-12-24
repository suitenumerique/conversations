"""Tests for the RAG eval dataset format."""

import json

import pytest

from chat.rag_evals.dataset import (
    EXAMPLE,
    DatasetError,
    Question,
    Source,
    document_names,
    load_dataset,
)


def _write_dataset(path, questions: str, dataset_json='{"format_version": 1, "name": "mine"}'):
    """A dataset with one document, `a.md`, and the given questions.jsonl text."""
    (path / "documents").mkdir()
    (path / "documents" / "a.md").write_text("# A")
    (path / "documents" / ".DS_Store").write_bytes(b"\0")
    (path / "dataset.json").write_text(dataset_json)
    (path / "questions.jsonl").write_text(questions, encoding="utf-8-sig")
    return path


def test_the_example_loads():
    """Every question of the example points to one of its documents."""
    dataset = load_dataset(EXAMPLE)

    assert (dataset.name, len(dataset.questions)) == ("example", 6)
    documents = {source.document for q in dataset.questions for source in q.sources}
    assert documents <= set(document_names(dataset.documents_dir))
    assert all(q.expected_answer for q in dataset.questions)
    assert dataset.unknown_fields == frozenset()
    assert dataset.output_dir == EXAMPLE / "output"


def test_only_id_and_question_are_required(tmp_path):
    """A BOM and blank lines are accepted, unknown fields are collected, also in a source,
    hidden files are not documents. `document` and `expected_spans` are the short form of
    one source."""
    lines = [
        {"id": "q1", "question": "?"},
        {"id": "q2", "question": "Et A ?", "document": "a.md", "expected_spans": ["A"], "extra": 1},
        {
            "id": "q3",
            "question": "A et B ?",
            "sources": [
                {"document": "a.md", "expected_spans": ["A"], "spans": []},
                {"document": "b.md"},
            ],
        },
    ]
    _write_dataset(tmp_path, "\n".join(json.dumps(line) for line in lines) + "\n\n")
    (tmp_path / "documents" / "b.md").write_text("# B")

    dataset = load_dataset(tmp_path)

    assert dataset.questions == [
        Question("q1", "?"),
        Question("q2", "Et A ?", sources=(Source("a.md", ("A",)),)),
        Question("q3", "A et B ?", sources=(Source("a.md", ("A",)), Source("b.md"))),
    ]
    assert dataset.unknown_fields == {"extra", "sources.spans"}
    assert document_names(dataset.documents_dir) == ["a.md", "b.md"]


@pytest.mark.parametrize(
    ("dataset_json", "questions", "match"),
    [
        ('{"format_version": 2, "name": "x"}', '{"id": "a", "question": "?"}', "format_version 2"),
        (None, '{"id": "a"}', "line 1: missing question"),
        (None, '{"id": "a", "question": "?"}\n{"id": "a", "question": "?"}', "duplicate id a"),
        (None, '{"id": "a", "question": "?", "document": "b.md"}', "b.md"),
        (None, '{"id": "a", "question": "?", "document": "../a.md"}', r"\.\./a\.md"),
        (None, '{"id": "a", "question": "?"}\n{"id": "b", "question": ', "line 2"),
        (None, '["a", "?"]', "line 1: not a JSON object"),
        ('{"format_version": 1,', '{"id": "a", "question": "?"}', "dataset.json: Expecting"),
        ("[]", '{"id": "a", "question": "?"}', "dataset.json: not a JSON object"),
        ('{"format_version": 1, "name": "../x"}', '{"id": "a", "question": "?"}', "name ../x"),
        (None, '{"id": 1, "question": "?"}', "line 1: id must be a string"),
        (None, '{"id": "a", "question": "?", "type": ["fact"]}', "line 1: type must be a string"),
        (None, '{"id": "a", "question": "?", "type": "all"}', "line 1: type all is reserved"),
        (None, '{"id": "a", "question": "?", "expected_spans": ["A"]}', "needs a document"),
        (None, '{"id": "a", "question": "?", "expected_spans": "A"}', "must be a list of strings"),
        (
            None,
            '{"id": "a", "question": "?", "document": "a.md", "sources": [{"document": "a.md"}]}',
            "line 1: use sources or document",
        ),
        (None, '{"id": "a", "question": "?", "document": []}', "is not a file"),
        (None, '{"id": "a", "question": "?", "sources": []}', "sources must be a non-empty list"),
        (None, '{"id": "a", "question": "?", "sources": ["a.md"]}', "non-empty list of objects"),
        (
            None,
            '{"id": "a", "question": "?", "sources": [{"expected_spans": ["A"]}]}',
            "needs a document",
        ),
        (None, '{"id": "a", "question": "?", "sources": [{"document": "b.md"}]}', "b.md is not a"),
        (
            None,
            '{"id": "a", "question": "?", "sources": [{"document": "a.md"}, {"document": "a.md"}]}',
            "a.md is listed twice",
        ),
        (
            None,
            '{"id": "a", "question": "?", '
            '"sources": [{"document": "a.md", "expected_spans": "A"}]}',
            "must be a list of strings",
        ),
    ],
)
def test_a_broken_dataset_is_refused(tmp_path, dataset_json, questions, match):
    """Errors name what to fix, before anything is paid for."""
    if dataset_json:
        _write_dataset(tmp_path, questions, dataset_json)
    else:
        _write_dataset(tmp_path, questions)

    with pytest.raises(DatasetError, match=match):
        load_dataset(tmp_path)


def test_a_folder_without_dataset_json_is_refused(tmp_path):
    """A wrong path fails with the file it looked for."""
    with pytest.raises(DatasetError, match="dataset.json"):
        load_dataset(tmp_path)


def test_a_dataset_needs_questions_and_documents(tmp_path):
    """A missing questions.jsonl or an empty documents/ fails with what is missing."""
    _write_dataset(tmp_path, '{"id": "a", "question": "?"}')
    (tmp_path / "questions.jsonl").unlink()
    with pytest.raises(DatasetError, match="questions.jsonl not found"):
        load_dataset(tmp_path)

    (tmp_path / "questions.jsonl").write_text('{"id": "a", "question": "?"}')
    (tmp_path / "documents" / "a.md").unlink()
    with pytest.raises(DatasetError, match="no documents"):
        load_dataset(tmp_path)
