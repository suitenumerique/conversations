"""Tests for the doc-level retrieval metrics."""

import pytest

from chat.rag_evals.metrics import QuestionResult, compute_metrics


def test_compute_metrics_uses_chunk_ranks_and_keeps_empty_results():
    """Ranks count chunks, not distinct documents, empty results stay in the denominator,
    and questions answered without a search are counted."""
    results = [
        QuestionResult("q1", "Usuelle", "a.md", ["a.md", "b.md"], 2, 100.0),
        QuestionResult("q2", "Usuelle", "a.md", ["b.md"] * 4 + ["a.md"], 5, 200.0),
        QuestionResult("q3", "Complexe", "b.md", [], 0, 300.0, agent_searched=False),
    ]
    metrics = compute_metrics(results)

    assert metrics["all"]["n"] == 3
    assert metrics["all"]["hit@1"] == pytest.approx(1 / 3)
    assert metrics["all"]["hit@4"] == pytest.approx(1 / 3)
    assert metrics["all"]["found"] == pytest.approx(2 / 3)
    assert metrics["all"]["mrr"] == pytest.approx((1 + 1 / 5 + 0) / 3)
    assert metrics["all"]["empty_rate"] == pytest.approx(1 / 3)
    assert metrics["all"]["no_search"] == pytest.approx(1 / 3)
    assert metrics["all"]["latency_p50_ms"] == 200.0
    assert metrics["Complexe"] == pytest.approx(
        {
            "hit@1": 0,
            "hit@4": 0,
            "found": 0,
            "mrr": 0,
            "empty_rate": 1,
            "no_search": 1,
            "n": 1,
        }
    )


def test_scores_are_averaged_over_the_questions_that_have_them():
    """A verdict counts only for the questions that got it, rank scores only for those with
    a gold document. A question without a type is only in `all`."""
    results = [
        QuestionResult("q1", "Usuelle", "a.md", [], 0, 1.0, verdicts={"correct": True}),
        QuestionResult(
            "q2", None, "a.md", ["a.md"], 1, 1.0, verdicts={"correct": False, "faithful": True}
        ),
        QuestionResult("q3", None, None, ["a.md"], 1, 1.0, verdicts={"faithful": False}),
    ]
    metrics = compute_metrics(results)

    assert (metrics["all"]["correct"], metrics["all"]["faithful"]) == (0.5, 0.5)
    assert (metrics["all"]["found"], metrics["all"]["n"]) == (0.5, 3)
    assert list(metrics) == ["all", "Usuelle"]
