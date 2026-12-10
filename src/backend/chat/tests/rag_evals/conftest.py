"""Fixtures shared by the RAG eval tests."""

import json

import pytest

from chat.rag_evals import anssi


@pytest.fixture(name="no_extra_questions", autouse=True)
def no_extra_questions_fixture(tmp_path, monkeypatch):
    """Our `anssi` questions refer to ANSSI questions the test CSV lacks: ask none."""
    monkeypatch.setattr(anssi, "EXTRA_QUESTIONS", tmp_path / "extra.json")
    anssi.EXTRA_QUESTIONS.write_text(json.dumps({"no_answer": [], "follow_up": []}))
