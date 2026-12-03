"""Tests for the doc-level retrieval metrics."""

import pytest

from chat.rag_evals.metrics import QuestionResult, compute_metrics, paired_permutation_test


def test_compute_metrics_uses_chunk_ranks_and_keeps_empty_results():
    """Ranks count chunks, not distinct guides, empty results stay in the denominator,
    and searches the agent was forced into are counted."""
    results = [
        QuestionResult("q1", "Usuelle", "GAUT", ["GAUT", "GHYG"], 100.0),
        QuestionResult("q2", "Usuelle", "GAUT", ["GHYG"] * 4 + ["GAUT"], 200.0),
        QuestionResult("q3", "Complexe", "GHYG", [], 300.0, agent_searched=False),
    ]
    metrics = compute_metrics(results)

    assert metrics["all"]["n"] == 3
    assert metrics["all"]["hit@1"] == pytest.approx(1 / 3)
    assert metrics["all"]["hit@4"] == pytest.approx(1 / 3)
    assert metrics["all"]["hit@5"] == pytest.approx(2 / 3)
    assert metrics["all"]["mrr"] == pytest.approx((1 + 1 / 5 + 0) / 3)
    assert metrics["all"]["empty_rate"] == pytest.approx(1 / 3)
    assert metrics["all"]["no_search"] == pytest.approx(1 / 3)
    assert metrics["all"]["latency_p50_ms"] == 200.0
    assert metrics["Complexe"] == pytest.approx(
        {
            "hit@1": 0,
            "hit@4": 0,
            "hit@5": 0,
            "hit@10": 0,
            "hit@20": 0,
            "mrr": 0,
            "empty_rate": 1,
            "no_search": 1,
            "n": 1,
            "n_passage": 0,
        }
    )


def test_passage_recall_is_averaged_over_the_questions_with_a_gold_passage():
    """Questions without a gold passage are left out, and counted out of `n_passage`."""
    results = [
        QuestionResult("q1", "Usuelle", "GAUT", ["GAUT"], 1.0, passage={"passage@4": 1.0}),
        QuestionResult("q2", "Usuelle", "GAUT", ["GAUT"], 1.0, passage={"passage@4": 0.5}),
        QuestionResult("q3", "Complexe", "GAUT", ["GAUT"], 1.0),
    ]
    metrics = compute_metrics(results)

    assert metrics["all"]["passage@4"] == pytest.approx(0.75)
    assert (metrics["all"]["n"], metrics["all"]["n_passage"]) == (3, 2)
    assert "passage@4" not in metrics["Complexe"]


def test_paired_permutation_test_separates_real_gains_from_noise():
    """A consistent gain is significant, swapped wins are not, identical runs give p = 1.

    In the last case no sign flip gives a smaller mean, so p is 1 despite float rounding."""
    assert paired_permutation_test([0.0] * 30, [1.0] * 30) < 0.001
    assert paired_permutation_test([0.0, 1.0] * 15, [1.0, 0.0] * 15) > 0.5
    assert paired_permutation_test([1.0] * 10, [1.0] * 10) == 1.0
    assert paired_permutation_test([1 / 2, 1 / 3, 1 / 2], [1.0, 1 / 2, 0.0]) == 1.0
