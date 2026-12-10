"""Doc-level retrieval metrics and the paired significance test."""

import statistics
from dataclasses import dataclass, field

import numpy as np

# The production search returns at most 4 chunks.
KS: tuple[int, ...] = (1, 4)


@dataclass
class QuestionResult:  # pylint: disable=too-many-instance-attributes
    """What the agent's searches returned for one question, and its answer's verdicts.

    `ranked_refs` holds the guide ref of each returned chunk, in Albert order and
    across the agent's searches in call order, duplicates kept, so ranks are the
    chunk positions the agent sees. The first `first_search` of them are its first
    search's, which the ranks are taken from (all of them when None, in records made
    before it). `gold_ref` is empty when the question has no
    single gold document, which leaves it out of the rank scores.
    `agent_searched` is False when the agent answered without searching.
    `passage` holds the passage scores, None when the question has no gold passage.
    `verdicts` are the answer's, None when one does not apply to the question.
    """

    question_id: str
    type: str
    gold_ref: str
    ranked_refs: list[str]
    latency_ms: float
    agent_searched: bool = True
    passage: dict[str, float] | None = None
    verdicts: dict[str, bool | None] = field(default_factory=dict)
    first_search: int | None = None


def question_scores(result: QuestionResult) -> dict[str, float]:
    """hit@k for each k and the reciprocal rank of the first gold chunk in the first search,
    whether any search found the gold guide, the passage scores and the verdicts that apply."""
    verdicts = {name: float(v) for name, v in result.verdicts.items() if v is not None}
    if not result.gold_ref:
        return verdicts
    first = result.ranked_refs[: result.first_search]
    rank = next((position for position, ref in enumerate(first, 1) if ref == result.gold_ref), None)
    scores = {f"hit@{k}": float(rank is not None and rank <= k) for k in KS}
    scores["found"] = float(result.gold_ref in result.ranked_refs)
    scores["mrr"] = 1 / rank if rank else 0.0
    return scores | (result.passage or {}) | verdicts


def _mean_scores(results: list[QuestionResult]) -> dict[str, float]:
    per_question = [question_scores(result) for result in results]
    names = {name: None for scores in per_question for name in scores}
    metrics = {name: statistics.mean(s[name] for s in per_question if name in s) for name in names}
    metrics["empty_rate"] = statistics.mean(float(not r.ranked_refs) for r in results)
    metrics["no_search"] = statistics.mean(float(not r.agent_searched) for r in results)
    metrics["n"] = len(results)
    metrics["n_passage"] = sum(result.passage is not None for result in results)
    return metrics


def compute_metrics(results: list[QuestionResult]) -> dict[str, dict[str, float]]:
    """Mean scores over all questions and per question type, plus latency percentiles."""
    metrics = {"all": _mean_scores(results)}
    for question_type in sorted({result.type for result in results}):
        metrics[question_type] = _mean_scores([r for r in results if r.type == question_type])

    percentiles = statistics.quantiles(
        [result.latency_ms for result in results], n=100, method="inclusive"
    )
    metrics["all"]["latency_p50_ms"] = percentiles[49]
    metrics["all"]["latency_p95_ms"] = percentiles[94]
    return metrics


def paired_permutation_test(
    reference: list[float], candidate: list[float], n_resamples: int = 10_000, seed: int = 0
) -> float:
    """Two-sided p-value that `candidate` and `reference` score the same, question by question.

    Under the null hypothesis each per-question difference is as likely to
    have the opposite sign, so signs are flipped at random and the observed
    mean difference is compared to the resampled ones.
    """
    differences = np.asarray(candidate, dtype=float) - np.asarray(reference, dtype=float)
    if not differences.any():
        return 1.0
    signs = np.random.default_rng(seed).choice([-1.0, 1.0], size=(n_resamples, len(differences)))
    resampled = np.abs((signs * differences).mean(axis=1))
    # The tolerance keeps the resamples that equal the observed mean but for float rounding.
    count = np.count_nonzero(resampled >= abs(differences.mean()) - 1e-12)
    return float((count + 1) / (n_resamples + 1))
