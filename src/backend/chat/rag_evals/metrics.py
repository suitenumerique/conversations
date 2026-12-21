"""Doc-level retrieval metrics."""

import statistics
from dataclasses import dataclass, field

from django.conf import settings

# Below this share of an expected span, a chunk does not hold it.
MIN_SHARE = 0.5


def ks() -> tuple[int, ...]:
    """The cutoffs of the first search's scores: 1, 4 for runs to compare, and the number of
    chunks a search returns, to score all of them."""
    return tuple(sorted({1, 4, settings.RAG_SEARCH_RESULTS_COUNT}))


@dataclass
class QuestionResult:  # pylint: disable=too-many-instance-attributes
    """What the agent's searches returned for one question, and its answer's verdicts.

    `ranked_refs` holds the document file name of each returned chunk, in Albert order and
    across the agent's searches in call order, duplicates kept, so ranks are the
    chunk positions the agent sees. The first `first_search` of them are its first
    search's, which the ranks are taken from. A question without a gold document, or
    answered without searching (`agent_searched` False), has no rank scores: whether the
    agent searches does not depend on the search settings.
    `verdicts` are the answer's, those that apply to the question. `span` holds the
    scores of its expected spans, if any. `input_tokens` are those of the agent's run.
    """

    question_id: str
    type: str | None
    gold_ref: str | None
    ranked_refs: list[str]
    first_search: int
    latency_ms: float
    agent_searched: bool = True
    verdicts: dict[str, bool] = field(default_factory=dict)
    span: dict[str, float] = field(default_factory=dict)
    input_tokens: int = 0


def question_scores(result: QuestionResult) -> dict[str, float]:
    """hit@k for each k and the reciprocal rank of the first gold chunk in the first search,
    whether any search found the gold document, the span scores and the verdicts that
    apply. A correct answer whose spans the searches did not return is
    `correct_without_span`: from memory or from another passage."""
    verdicts = {name: float(verdict) for name, verdict in result.verdicts.items()}
    verdicts |= result.span
    if "span_recall" in result.span and "correct" in result.verdicts:
        verdicts["correct_without_span"] = float(
            result.verdicts["correct"] and result.span["span_recall"] < MIN_SHARE
        )
    if not result.gold_ref or not result.agent_searched:
        return verdicts
    first = result.ranked_refs[: result.first_search]
    rank = next((position for position, ref in enumerate(first, 1) if ref == result.gold_ref), None)
    scores = {f"hit@{k}": float(rank is not None and rank <= k) for k in ks()}
    scores["found"] = float(result.gold_ref in result.ranked_refs)
    scores["mrr"] = 1 / rank if rank else 0.0
    return scores | verdicts


def _mean_scores(results: list[QuestionResult]) -> dict[str, float]:
    per_question = [question_scores(result) for result in results]
    names = {name: None for scores in per_question for name in scores}
    metrics = {name: statistics.mean(s[name] for s in per_question if name in s) for name in names}
    if searched := [result for result in results if result.agent_searched]:
        metrics["empty_rate"] = statistics.mean(float(not r.ranked_refs) for r in searched)
    metrics["no_search"] = statistics.mean(float(not r.agent_searched) for r in results)
    metrics["n"] = len(results)
    return metrics


def compute_metrics(results: list[QuestionResult]) -> dict[str, dict[str, float]]:
    """Mean scores over all questions and per question type, plus latency percentiles and
    mean input tokens over all questions."""
    metrics = {"all": _mean_scores(results)}
    for question_type in sorted({result.type for result in results if result.type}):
        metrics[question_type] = _mean_scores([r for r in results if r.type == question_type])

    percentiles = statistics.quantiles(
        [result.latency_ms for result in results], n=100, method="inclusive"
    )
    metrics["all"]["latency_p50_ms"] = percentiles[49]
    metrics["all"]["latency_p95_ms"] = percentiles[94]
    metrics["all"]["input_tokens"] = statistics.mean(result.input_tokens for result in results)
    return metrics
