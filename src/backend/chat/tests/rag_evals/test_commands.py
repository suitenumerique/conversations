"""Tests for the RAG eval management commands."""

from datetime import UTC, datetime
from io import StringIO
from pathlib import Path

from django.core.management import CommandError, call_command

import pytest

from chat.management.commands import rag_eval_run
from chat.rag_evals import anssi, storage
from chat.rag_evals.indexing import IndexState
from chat.rag_evals.metrics import KS, QuestionResult
from chat.rag_evals.search import AgentQuery, EvalCollectionMissingError
from chat.rag_evals.storage import load_run

FIXTURES = Path(__file__).parent / "fixtures"


@pytest.fixture(name="eval_env")
def eval_env_fixture(tmp_path, monkeypatch):
    """Runs stored in tmp_path, a known index state, and no call to Albert or an LLM."""
    monkeypatch.setattr(anssi, "SOURCE_DIR", FIXTURES)
    monkeypatch.setattr(storage, "RUNS_DIR", tmp_path / "runs")
    monkeypatch.setattr(storage, "BASELINES_DIR", tmp_path / "baselines")
    monkeypatch.setattr(storage, "fetch_model_ids", lambda: ["bge-m3"])
    monkeypatch.setattr(
        rag_eval_run,
        "load_state",
        lambda index_name: IndexState(
            index_name=index_name,
            collection_id="7",
            documents={"GAUT": "70", "GHYG": "71"},
            parser="chat.agent_rag.document_converter.parser.AlbertParser",
            indexed_at=datetime(2026, 11, 30, tzinfo=UTC),
            albert_models=["bge-m3"],
        ),
    )
    # Only the first question has a gold passage, so a question type has none.
    monkeypatch.setattr(
        rag_eval_run,
        "load_gold_passages",
        lambda questions, _index_name: {questions[0].id: {("a", "b", "c", "d", "e")}},
    )
    monkeypatch.setattr(
        rag_eval_run,
        "rewrite_queries",
        lambda questions, _dataset, _model: {
            q.id: AgentQuery(q.text, searched=i > 0) for i, q in enumerate(questions)
        },
    )


def _retrieve(_backend, questions, queries=None, gold_passages=None):
    return [
        QuestionResult(
            q.id,
            q.type,
            q.gold_ref,
            [q.gold_ref],
            10.0 * i,
            queries is None or queries[q.id].searched,
            {f"passage@{k}": 0.5 for k in KS} if q.id in gold_passages else None,
        )
        for i, q in enumerate(questions, 1)
    ]


def _miss_everything(_backend, questions, _queries=None, **_kwargs):
    return [QuestionResult(q.id, q.type, q.gold_ref, [], 10.0) for q in questions]


def _missing_collection(_backend, _questions, _queries=None, **_kwargs):
    raise EvalCollectionMissingError("Eval collection not found, re-run make rag-eval-index")


@pytest.mark.usefixtures("eval_env")
def test_rag_eval_run_prints_metrics_compares_and_reports_missing_collection(monkeypatch, settings):
    """A saved run rewrites questions and prints per-type metrics, a baseline is compared,
    a lost collection fails."""
    monkeypatch.setattr(rag_eval_run, "retrieve", _retrieve)
    out = StringIO()

    call_command("rag_eval_run", "--save", stdout=out)

    assert "hit@4" in out.getvalue() and "Complexe" in out.getvalue()
    assert "passage@4" in out.getvalue() and "0.500" in out.getvalue()
    assert load_run("latest", "anssi")["metrics"]["all"]["no_search"] > 0
    assert load_run("latest", "anssi")["search_config"] == {
        "method": None,
        "limit": 20,
        "score_threshold": 0.6,
        "rewrite_model": settings.LLM_DEFAULT_MODEL_HRID,
    }

    call_command("rag_eval_baseline", stdout=StringIO())
    out = StringIO()
    call_command(
        "rag_eval_run", "--method", "hybrid", "--no-score-threshold", "--no-rewrite", stdout=out
    )
    assert "vs baseline:anssi" in out.getvalue()

    monkeypatch.setattr(rag_eval_run, "retrieve", _missing_collection)
    with pytest.raises(CommandError, match="rag-eval-index"):
        call_command("rag_eval_run", stdout=StringIO())


@pytest.mark.usefixtures("eval_env")
def test_rag_eval_run_saved_with_against_latest_compares_with_the_previous_run(monkeypatch):
    """`--save --against latest` compares with the run before, not with the run just saved."""
    monkeypatch.setattr(rag_eval_run, "retrieve", _retrieve)
    call_command("rag_eval_run", "--save", stdout=StringIO())
    previous_id = load_run("latest", "anssi")["run_id"]
    monkeypatch.setattr(rag_eval_run, "retrieve", _miss_everything)
    out = StringIO()

    call_command("rag_eval_run", "--save", "--against", "latest", stdout=out)

    assert load_run("latest", "anssi")["run_id"] != previous_id
    assert "-1.000" in out.getvalue()
