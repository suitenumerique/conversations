"""Tests for storing eval runs and comparing them."""

from datetime import UTC, datetime

import pytest

from chat.rag_evals import storage
from chat.rag_evals.compare import IncomparableRunsError, compare_runs
from chat.rag_evals.indexing import IndexState
from chat.rag_evals.metrics import QuestionResult, compute_metrics
from chat.rag_evals.storage import build_run_record, load_run, promote_baseline, save_run


def make_record(monkeypatch, models, hits):
    """A run record where question i is found at rank 1 when hits[i], else not at all."""
    monkeypatch.setattr(storage, "fetch_model_ids", lambda: models)
    results = [
        QuestionResult(
            f"GAUT.Q.{i}",
            "Usuelle",
            "GAUT",
            ["GAUT"] if hit else [],
            10.0,
            verdicts={"correct": hit, "faithful": True if hit else None},
        )
        for i, hit in enumerate(hits)
    ]
    state = IndexState(
        index_name="default",
        collection_id="7",
        documents={"GAUT": "70"},
        parser="chat.agent_rag.document_converter.parser.AlbertParser",
        indexed_at=datetime(2026, 11, 30, tzinfo=UTC),
        albert_models=models,
    )
    return build_run_record(
        results=results,
        state=state,
        dataset="anssi",
        comment=None,
    )


def test_compare_runs_flags_drift_and_refuses_other_datasets(monkeypatch, settings):
    """Deltas and significance are computed per question, on the verdicts too; changed
    settings and Albert models warn, other question sets refuse."""
    reference = make_record(monkeypatch, ["bge-m3"], [True] * 30)
    settings.RAG_SEARCH_METHOD = "hybrid"
    candidate = make_record(monkeypatch, ["bge-m3-v2"], [False] * 30)

    comparison = compare_runs(reference, candidate)

    assert comparison.deltas["all"]["hit@4"] == -1.0
    assert comparison.significant["hit@4"] is True
    assert comparison.p_values["mrr"] < 0.001
    assert any("albert_models" in warning for warning in comparison.warnings)
    assert any("RAG_SEARCH_METHOD" in warning for warning in comparison.warnings)
    assert comparison.deltas["all"]["correct"] == -1.0
    assert comparison.significant["correct"] is True
    with pytest.raises(IncomparableRunsError):
        compare_runs(reference, {**candidate, "dataset_sha256": "other"})


def test_compare_runs_compares_passages_only_on_the_same_questions(monkeypatch):
    """Passage recall is compared when both runs score the same questions, else a warning
    replaces its deltas and p-value, as for runs older than the metric."""

    def record(recalls):
        run = make_record(monkeypatch, ["bge-m3"], [True] * 31)
        for result, recall in zip(run["results"], recalls, strict=False):
            result["passage"] = {"passage@4": recall, "passage_found": recall}
        run["metrics"] = compute_metrics([QuestionResult(**result) for result in run["results"]])
        return run

    reference, candidate = record([0.0] * 30), record([1.0] * 30)
    comparison = compare_runs(reference, candidate)
    assert comparison.deltas["all"]["passage@4"] == 1.0
    assert comparison.significant["passage@4"] is True
    assert not comparison.warnings

    older = record([])
    for result in older["results"]:
        del result["passage"]
    for other in (older, record([0.0] * 31)):
        comparison = compare_runs(other, candidate)
        assert "passage@4" not in comparison.deltas["all"] | comparison.p_values
        assert "passage_found" not in comparison.deltas["all"]
        assert any("passage@k" in warning for warning in comparison.warnings)


def test_runs_are_saved_loaded_and_promoted_without_question_text(tmp_path, monkeypatch):
    """`latest` and `baseline:<name>` resolve, and records only carry ids and refs."""
    monkeypatch.setattr(storage, "RUNS_DIR", tmp_path / "runs")
    monkeypatch.setattr(storage, "BASELINES_DIR", tmp_path / "baselines")
    record = make_record(monkeypatch, ["bge-m3"], [True, False])

    save_run(record)
    promote_baseline("latest", "anssi")

    assert (
        load_run("latest", "anssi")
        == load_run(record["run_id"], "anssi")
        == load_run("baseline:anssi", "anssi")
    )
    assert (tmp_path / "runs" / "anssi" / f"{record['run_id']}.json").exists()
    assert record["index"] == {
        "index_name": "default",
        "collection_id": "7",
        "parser": "chat.agent_rag.document_converter.parser.AlbertParser",
        "indexed_at": "2026-11-30T00:00:00Z",
        "albert_models": ["bge-m3"],
    }
    assert record["results"][0] == {
        "question_id": "GAUT.Q.0",
        "type": "Usuelle",
        "gold_ref": "GAUT",
        "ranked_refs": ["GAUT"],
        "latency_ms": 10.0,
        "agent_searched": True,
        "passage": None,
        "verdicts": {"correct": True, "faithful": True},
        "first_search": None,
    }
    assert "search_config" not in record and "RAG_SEARCH_RESULTS_COUNT" in record["settings"]
