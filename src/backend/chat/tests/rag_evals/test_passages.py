"""Tests for scoring whether the search returned the passage that answers the question."""

import pytest

from chat.rag_evals import passages
from chat.rag_evals.base import Question
from chat.rag_evals.passages import load_gold_passages, passage_recalls

PASSAGE = "Le prouveur présente un ou plusieurs facteurs d'authentification au vérifieur."


def _question(question_id, expected_answer):
    return Question(question_id, "?", "GAUT", "Usuelle", expected_answer, "4")


def test_only_answers_quoted_from_the_guide_have_a_gold_passage(tmp_path, monkeypatch):
    """Case, accents, line breaks and Markdown are ignored; paraphrased, very short and
    missing answers have no gold passage. Words repeated elsewhere in the guide, as in a
    table of contents, are left out of the passage, so a chunk holding only them scores 0."""
    monkeypatch.setattr(passages, "DATA_DIR", tmp_path)
    (tmp_path / "parsed" / "anssi").mkdir(parents=True)
    (tmp_path / "parsed" / "anssi" / "GAUT.md").write_text(
        "# Titre\n\nSommaire : le prouveur présente un ou\n\n"
        "Le **prouveur** présente un ou\nplusieurs facteurs d'authentification "
        "au vérifieur.\n\nAutre texte."
    )

    gold = load_gold_passages(
        [
            _question("quoted", PASSAGE.upper()),
            _question("paraphrased", "On prouve son identité avec quelque chose que l'on possède."),
            _question("short", "Non."),
            _question("missing", ""),
        ],
        "anssi",
    )

    assert list(gold) == ["quoted"]
    assert passage_recalls(gold["quoted"], [PASSAGE])["passage@1"] == 1.0
    assert passage_recalls(gold["quoted"], ["Sommaire : le prouveur présente un ou"]) == {
        "passage@1": 0.0,
        "passage@4": 0.0,
        "passage_found": 0.0,
    }


def test_passage_recalls_accumulate_over_the_first_k_chunks(tmp_path, monkeypatch):
    """A passage split over two chunks is only fully found once both are in the first k."""
    monkeypatch.setattr(passages, "DATA_DIR", tmp_path)
    (tmp_path / "parsed" / "anssi").mkdir(parents=True)
    first, second = "un deux trois quatre cinq six", "sept huit neuf dix onze douze"
    (tmp_path / "parsed" / "anssi" / "GAUT.md").write_text(f"{first} {second}")
    gold = load_gold_passages([_question("q", f"{first} {second}")], "anssi")["q"]

    recalls = passage_recalls(gold, [first, "hors sujet", "", "", second])

    # 8 sequences of 5 words: 2 in each chunk, and 4 lost at the chunk boundary.
    assert recalls["passage@1"] == pytest.approx(2 / 8)
    assert recalls["passage@4"] == pytest.approx(2 / 8)
    assert recalls["passage_found"] == pytest.approx(4 / 8)
    # Only the first search's chunks count for passage@k.
    after_an_empty_search = passage_recalls(gold, [first, second], first_search=0)
    assert after_an_empty_search["passage@4"] == 0.0
    assert after_an_empty_search["passage_found"] == pytest.approx(4 / 8)
    assert passage_recalls(gold, [])["passage@4"] == 0.0
