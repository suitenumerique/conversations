"""Tests for the RAG eval management commands."""

from datetime import UTC, datetime
from io import StringIO
from pathlib import Path

from django.core.management import CommandError, call_command

import pytest

from chat.management.commands import rag_eval_run
from chat.rag_evals import agent_run, anssi, storage
from chat.rag_evals.agent_run import QuestionRun, Search
from chat.rag_evals.indexing import IndexState
from chat.rag_evals.storage import load_run

FIXTURES = Path(__file__).parent / "fixtures"


def _runs(found):
    """An agent that searched each question and got its gold guide when `found`."""

    async def run_questions(_dataset, questions, _collection_id, _attachments):
        runs = [
            QuestionRun(
                question_id=q.id,
                type=q.type,
                gold_ref=q.gold_ref,
                answer="Réponse",
                memory_answer=None,
                searches=[Search(q.text, None, [q.gold_ref if found else "GHOM"], ["..."])],
                latency_ms=10.0 * i,
                verdicts={"correct": found},
                reasons={},
                input_tokens=1,
                output_tokens=1,
            )
            for i, q in enumerate(questions, 1)
        ]
        return runs, {}

    return run_questions


@pytest.fixture(name="eval_env")
def eval_env_fixture(tmp_path, monkeypatch):
    """Runs stored in tmp_path, a known index state, and no call to Albert or an LLM."""
    monkeypatch.setattr(anssi, "SOURCE_DIR", FIXTURES)
    monkeypatch.setattr(agent_run, "DATA_DIR", tmp_path)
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
    monkeypatch.setattr(rag_eval_run, "load_gold_passages", lambda _questions, _index: {})
    monkeypatch.setattr(rag_eval_run, "run_questions", _runs(found=True))


@pytest.mark.usefixtures("eval_env")
def test_rag_eval_run_compares_full_runs_and_skips_samples(monkeypatch):
    """A full run is compared with the baseline; a sample is not, unless asked, which fails
    without saving it. `--save --against latest` compares with the run before, not with the
    run just saved."""
    call_command("rag_eval_run", "--save", stdout=StringIO())
    call_command("rag_eval_baseline", stdout=StringIO())
    previous_id = load_run("latest", "anssi")["run_id"]
    monkeypatch.setattr(rag_eval_run, "run_questions", _runs(found=False))
    out = StringIO()

    call_command("rag_eval_run", "--save", "--against", "latest", stdout=out)

    assert load_run("latest", "anssi")["run_id"] != previous_id
    assert "vs latest" in out.getvalue() and "-1.000" in out.getvalue()

    out = StringIO()
    call_command("rag_eval_run", "--questions", "1", stdout=out)
    assert "No comparison with baseline:anssi" in out.getvalue()
    with pytest.raises(CommandError, match="question sets"):
        call_command(
            "rag_eval_run", "--questions", "1", "--save", "--against", "latest", stdout=StringIO()
        )
    assert load_run("latest", "anssi")["metrics"]["all"]["n"] == 3


@pytest.mark.usefixtures("eval_env")
def test_a_missing_reference_fails_before_any_question_runs(monkeypatch):
    """The questions are paid for, so a wrong `--against` is caught first."""

    async def run_questions(*_args):
        raise AssertionError("the questions ran")

    monkeypatch.setattr(rag_eval_run, "run_questions", run_questions)

    with pytest.raises(CommandError, match="No saved run"):
        call_command("rag_eval_run", "--against", "latest", stdout=StringIO())


@pytest.mark.usefixtures("eval_env")
@pytest.mark.parametrize(
    "option", ["--method", "--model", "--no-rewrite", "--limit", "--score-threshold"]
)
def test_run_has_no_behaviour_options(option):
    """What the eval measures is set by the code and the settings only."""
    with pytest.raises(CommandError, match="unrecognized arguments"):
        call_command("rag_eval_run", option, "x", stdout=StringIO())
