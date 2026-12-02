"""Tests for loading the ANSSI Q/A set."""

from pathlib import Path

import respx
from httpx import Response

from chat.rag_evals import anssi
from chat.rag_evals.anssi import load_guides, load_questions
from chat.rag_evals.base import dataset_sha256

FIXTURES = Path(__file__).parent / "fixtures"


def test_load_questions_parses_source_csv_and_drops_excluded_guide():
    """The disclaimer, quoted multi-line answers and padded questions parse; GHOM is dropped."""
    guides = load_guides(FIXTURES / "jointure-nom-guide.csv")
    questions = load_questions(FIXTURES / "questions_avec_verite_terrain.csv", guides)

    assert [g.ref for g in guides] == ["GAUT", "GHYG"]
    assert guides[0].url == f"{anssi.GUIDES_URL}/gaut.pdf"
    assert [q.id for q in questions] == ["GAUT.Q.1", "GAUT.Q.2", "GHYG.Q.1"]
    assert questions[1].text == "Comment combiner deux facteurs ?"
    assert questions[1].type == "Complexe"
    assert questions[0].gold_ref == "GAUT"
    assert questions[0].expected_answer.endswith("# Il prouve une identité.")
    pairs = [(q.id, q.gold_ref) for q in questions]
    assert dataset_sha256(pairs) == dataset_sha256(reversed(pairs))


@respx.mock
def test_source_file_is_downloaded_once_at_the_pinned_commit(tmp_path, monkeypatch):
    """A missing CSV is fetched from the pinned commit, then read from disk."""
    monkeypatch.setattr(anssi, "SOURCE_DIR", tmp_path / "source")
    route = respx.get(f"{anssi.SOURCE_URL}/guides.csv").mock(
        return_value=Response(200, content=b"REF\n")
    )

    assert anssi.source_file("guides.csv").read_bytes() == b"REF\n"
    assert anssi.source_file("guides.csv").exists()
    assert route.call_count == 1
    assert anssi.SOURCE_COMMIT in anssi.SOURCE_URL
