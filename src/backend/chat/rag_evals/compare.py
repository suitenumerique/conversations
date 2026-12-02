"""Compare two eval runs question by question."""

from pydantic import BaseModel

from chat.rag_evals.metrics import QuestionResult, paired_permutation_test, question_scores

SIGNIFICANCE_LEVEL = 0.05
TESTED_METRICS = ("hit@4", "hit@5", "mrr")
DRIFT_FIELDS = (
    ("search_config", "rewrite_model"),
    ("albert_models",),
    ("index", "collection_id"),
    ("index", "parser"),
    ("index", "indexed_at"),
    # A smaller limit caps every hit@k above it.
    ("search_config", "limit"),
)


class IncomparableRunsError(ValueError):
    """The runs were made on different question sets."""


class Comparison(BaseModel):
    """Candidate minus reference, with p-values on `all` for the tested metrics."""

    deltas: dict[str, dict[str, float]]
    p_values: dict[str, float]
    significant: dict[str, bool]
    warnings: list[str]


def _field(record: dict, path: tuple[str, ...]):
    value = record
    for key in path:
        value = value.get(key) if isinstance(value, dict) else None
    return value


def _scores_by_question(record: dict) -> dict[str, dict[str, float]]:
    return {
        result["question_id"]: question_scores(QuestionResult(**result))
        for result in record["results"]
    }


def compare_runs(reference: dict, candidate: dict) -> Comparison:
    """Metric deltas, paired permutation p-values, and warnings on query, Albert or index drift."""
    if reference["dataset_sha256"] != candidate["dataset_sha256"]:
        raise IncomparableRunsError(
            "The runs used different question sets (dataset_sha256 differs)"
        )

    warnings = [
        f"{'.'.join(path)} differs: {_field(reference, path)} -> {_field(candidate, path)}"
        for path in DRIFT_FIELDS
        if _field(reference, path) != _field(candidate, path)
    ]

    deltas = {
        group: {
            name: value - reference["metrics"][group][name]
            for name, value in metrics.items()
            if name != "n" and name in reference["metrics"][group]
        }
        for group, metrics in candidate["metrics"].items()
        if group in reference["metrics"]
    }

    reference_scores = _scores_by_question(reference)
    candidate_scores = _scores_by_question(candidate)
    question_ids = sorted(reference_scores)
    p_values = {
        name: paired_permutation_test(
            [reference_scores[qid][name] for qid in question_ids],
            [candidate_scores[qid][name] for qid in question_ids],
        )
        for name in TESTED_METRICS
    }
    return Comparison(
        deltas=deltas,
        p_values=p_values,
        significant={name: p < SIGNIFICANCE_LEVEL for name, p in p_values.items()},
        warnings=warnings,
    )
