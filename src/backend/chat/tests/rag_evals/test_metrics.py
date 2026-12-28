"""Tests for the doc-level retrieval metrics."""

import pytest

from chat.rag_evals.metrics import QuestionResult, compute_metrics, question_scores


def test_compute_metrics_uses_chunk_ranks_and_keeps_empty_results(settings):
    """Ranks count chunks, not distinct documents, up to every chunk a search returns, and
    empty results stay in the denominator. A question answered without a search is counted
    apart, not as a retrieval miss."""
    settings.RAG_SEARCH_RESULTS_COUNT = 5
    results = [
        QuestionResult("q1", "Usuelle", ["a.md"], ["a.md", "b.md"], 2, 100.0),
        QuestionResult("q2", "Usuelle", ["a.md"], ["b.md"] * 4 + ["a.md"], 5, 200.0),
        QuestionResult("q3", "Usuelle", ["a.md"], [], 0, 250.0),
        QuestionResult("q4", "Complexe", ["b.md"], [], 0, 300.0, agent_searched=False),
    ]
    metrics = compute_metrics(results)

    assert metrics["all"]["n"] == 4
    assert metrics["all"]["hit@1"] == pytest.approx(1 / 3)
    assert metrics["all"]["hit@4"] == pytest.approx(1 / 3)
    assert metrics["all"]["hit@5"] == pytest.approx(2 / 3)
    assert metrics["all"]["found"] == pytest.approx(2 / 3)
    assert metrics["all"]["mrr"] == pytest.approx((1 + 1 / 5 + 0) / 3)
    assert metrics["all"]["empty_rate"] == pytest.approx(1 / 3)
    assert metrics["all"]["no_search"] == pytest.approx(1 / 4)
    assert metrics["all"]["latency_p50_ms"] == 225.0
    assert metrics["Complexe"] == {"no_search": 1, "n": 1}


def test_scores_are_averaged_over_the_questions_that_have_them():
    """A verdict counts only for the questions that got it, rank scores only for those with
    a gold document. A question without a type is only in `all`."""
    results = [
        QuestionResult("q1", "Usuelle", ["a.md"], [], 0, 1.0, verdicts={"correct": True}),
        QuestionResult(
            "q2", None, ["a.md"], ["a.md"], 1, 1.0, verdicts={"correct": False, "faithful": True}
        ),
        QuestionResult("q3", None, [], ["a.md"], 1, 1.0, verdicts={"faithful": False}),
    ]
    metrics = compute_metrics(results)

    assert (metrics["all"]["correct"], metrics["all"]["faithful"]) == (0.5, 0.5)
    assert (metrics["all"]["found"], metrics["all"]["n"]) == (0.5, 3)
    assert list(metrics) == ["all", "Usuelle"]
    assert "span_recall@4" not in metrics["all"]


def test_a_correct_answer_without_the_span_retrieved_is_flagged():
    """A correct answer the chunks could not have given came from the model's memory.
    Span scores are averaged over the questions that have a span."""
    unretrieved = {"parsed": 1.0, "span_recall@4": 0.0, "span_recall": 0.0}
    retrieved = {"parsed": 1.0, "span_recall@4": 1.0, "span_recall": 1.0}
    results = [
        QuestionResult(
            "q1", None, ["a.md"], [], 0, 1.0, verdicts={"correct": True}, span=unretrieved
        ),
        QuestionResult(
            "q2", None, ["a.md"], ["a.md"], 1, 1.0, verdicts={"correct": True}, span=retrieved
        ),
        QuestionResult(
            "q3", None, ["a.md"], ["a.md"], 1, 1.0, verdicts={"correct": False}, span=unretrieved
        ),
        QuestionResult("q4", None, ["a.md"], ["a.md"], 1, 1.0, verdicts={"correct": True}),
    ]
    metrics = compute_metrics(results)["all"]

    assert metrics["correct_without_span"] == pytest.approx(1 / 3)
    assert metrics["span_recall@4"] == pytest.approx(1 / 3)
    assert metrics["correct"] == 0.75


def test_a_question_needing_several_documents_is_scored_on_each_of_them():
    """Finding one document of two, even in two chunks, is half the recall and not a
    success. A correct answer without a needed document is flagged even with half of the
    spans. With one document, the scores are those of `hit@k` and `found`."""
    both = ["a.md", "b.md"]
    half = {"parsed": 1.0, "span_recall": 0.5}
    partial = QuestionResult(
        "q1", "Multi", both, ["a.md"] * 2, 2, 1.0, verdicts={"correct": True}, span=half
    )
    later = QuestionResult("q2", "Multi", both, ["a.md", "c.md", "b.md"], 2, 1.0)
    single = QuestionResult("q3", "Simple", ["a.md"], ["b.md", "a.md"], 2, 1.0)

    scores = question_scores(partial)
    assert (scores["doc_recall@4"], scores["doc_recall"], scores["all_found"]) == (0.5, 0.5, 0.0)
    assert scores["correct_without_span"] == 1.0
    scores = question_scores(later)
    assert (scores["doc_recall@4"], scores["doc_recall"], scores["all_found"]) == (0.5, 1.0, 1.0)

    metrics = compute_metrics([partial, later, single])
    assert not {"hit@4", "found", "mrr"} & metrics["Multi"].keys()
    overall = metrics["all"]
    assert (overall["hit@1"], overall["found"], overall["mrr"]) == (0.0, 1.0, 0.5)
    simple = metrics["Simple"]
    assert (simple["doc_recall@1"], simple["doc_recall@4"]) == (simple["hit@1"], simple["hit@4"])
    assert simple["doc_recall"] == simple["all_found"] == simple["found"]
