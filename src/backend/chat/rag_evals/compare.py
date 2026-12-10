"""Compare two eval runs question by question."""

from pydantic import BaseModel

from chat.rag_evals.metrics import QuestionResult, paired_permutation_test, question_scores
from chat.rag_evals.storage import SETTINGS

SIGNIFICANCE_LEVEL = 0.05
TESTED_METRICS = ("hit@4", "mrr", "found", "passage@4", "correct")
DRIFT_FIELDS = (
    *(("settings", name) for name in SETTINGS),
    ("albert_models",),
    ("index", "collection_id"),
    ("index", "parser"),
    ("index", "indexed_at"),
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


def _with_passage(scores: dict[str, dict[str, float]]) -> set[str]:
    """Ids of the questions scored on a gold passage."""
    return {question_id for question_id, names in scores.items() if "passage@4" in names}


def compare_runs(reference: dict, candidate: dict) -> Comparison:
    """Metric deltas, paired permutation p-values, and warnings on settings, Albert or index
    drift."""
    if reference["dataset_sha256"] != candidate["dataset_sha256"]:
        raise IncomparableRunsError(
            "The runs used different question sets (dataset_sha256 differs)"
        )

    warnings = [
        f"{'.'.join(path)} differs: {_field(reference, path)} -> {_field(candidate, path)}"
        for path in DRIFT_FIELDS
        if _field(reference, path) != _field(candidate, path)
    ]

    reference_scores = _scores_by_question(reference)
    candidate_scores = _scores_by_question(candidate)
    same_passages = _with_passage(reference_scores) == _with_passage(candidate_scores)
    if not same_passages:
        warnings.append("The runs have gold passages for different questions: no passage@k delta")

    deltas = {
        group: {
            name: value - reference["metrics"][group][name]
            for name, value in metrics.items()
            if name not in ("n", "n_passage")
            and name in reference["metrics"][group]
            and (same_passages or not name.startswith("passage"))
        }
        for group, metrics in candidate["metrics"].items()
        if group in reference["metrics"]
    }

    p_values = {}
    for name in TESTED_METRICS:
        if name.startswith("passage") and not same_passages:
            continue
        question_ids = [
            qid
            for qid in sorted(reference_scores)
            if name in reference_scores[qid] and name in candidate_scores[qid]
        ]
        if question_ids:
            p_values[name] = paired_permutation_test(
                [reference_scores[qid][name] for qid in question_ids],
                [candidate_scores[qid][name] for qid in question_ids],
            )
    return Comparison(
        deltas=deltas,
        p_values=p_values,
        significant={name: p < SIGNIFICANCE_LEVEL for name, p in p_values.items()},
        warnings=warnings,
    )
