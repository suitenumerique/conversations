"""Tests for the Service-Public.fr Q/A set."""

import io
import json

import pandas as pd
import respx
from httpx import Response

from chat.rag_evals import datasets, service_public


def _chunk(doc_id, index, title, text, questions=()):
    return {
        "doc_id": doc_id,
        "chunk_index": index,
        "title": title,
        "introduction": f"Intro {doc_id}.",
        "text": text,
        "audience": "Particuliers",
        "related_questions": json.dumps(
            [
                {"sid": sid, "url": f"https://example.org/{sid}", "question": q}
                for sid, q in questions
            ]
        ),
    }


def _snapshot() -> bytes:
    rows = [
        _chunk("F1", 2, "Comment faire X ?", "Étape deux."),
        _chunk("F1", 1, "Comment faire X ?", "Étape une."),
        _chunk(
            "F2",
            1,
            "Carte grise",
            "Voir aussi : Où déclarer Y ?",
            questions=[
                ("F1", "Comment faire X ?"),
                ("F3", "Où déclarer Y ?"),
                ("F4", "Question qui n'est pas un titre ?"),
            ],
        ),
        _chunk("F3", 1, "Où déclarer Y ?", "En ligne."),
        _chunk("F4", 1, "Autre titre", "Corps."),
    ]
    buffer = io.BytesIO()
    pd.DataFrame(rows).to_parquet(buffer)
    return buffer.getvalue()


@respx.mock
def test_service_public_questions_are_page_titles_searched_in_untitled_bodies(
    tmp_path, monkeypatch
):
    """The snapshot is downloaded once; a question is kept only when it is its page's title
    and appears in no indexed body, and bodies are indexed without their title."""
    monkeypatch.setattr(service_public, "SNAPSHOT_PATH", tmp_path / "snapshot.parquet")
    download = respx.get(service_public.SNAPSHOT_URL).mock(
        return_value=Response(200, content=_snapshot())
    )

    questions = datasets.load_questions("service-public")
    load_documents, parser = datasets.document_loader("service-public")
    pages = load_documents(None, None)

    assert download.call_count == 1
    assert [(q.id, q.text, q.gold_ref, q.type) for q in questions] == [
        ("F1", "Comment faire X ?", "F1", "Particuliers")
    ]
    assert pages["F1"] == "Intro F1.\n\nÉtape une.\n\nÉtape deux."
    assert sorted(pages) == ["F1", "F2", "F3", "F4"]
    assert "Service-Public" in parser
