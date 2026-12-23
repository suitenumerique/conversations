"""Save eval runs as JSON.

Records hold question ids, document names and metrics only, never question or
answer text.
"""

import json
import os
import subprocess
from dataclasses import asdict
from datetime import UTC, datetime
from pathlib import Path
from typing import Literal

from django.conf import settings

from chat.rag_evals.dataset import Dataset
from chat.rag_evals.indexing import IndexState
from chat.rag_evals.metrics import QuestionResult, compute_metrics

type Mode = Literal["agent", "retrieval"]

# The settings that change what a run measures, recorded to flag them between runs.
SETTINGS = (
    "LLM_DEFAULT_MODEL_HRID",
    "LLM_EVAL_JUDGE_MODEL_HRID",
    "RAG_DOCUMENT_PARSER",
    "RAG_DOCUMENT_SEARCH_BACKEND",
    "RAG_SEARCH_METHOD",
    "RAG_SEARCH_SCORE_THRESHOLD",
    "RAG_SEARCH_RESULTS_COUNT",
)
# With exactly one search per question, `found` and `span_recall` repeat the scores at the
# largest k, and `no_search` is always 0.
MULTI_SEARCH_METRICS = ("found", "span_recall", "no_search")


def _git(*args: str) -> str | None:
    try:
        return subprocess.run(  # noqa: S603
            ["git", *args],  # noqa: S607
            capture_output=True,
            check=True,
            cwd=Path(__file__).parent,
            text=True,
        ).stdout.strip()
    except OSError, subprocess.CalledProcessError:
        return None


def git_meta() -> dict:
    """Commit and dirty flag, from the env `make` passes into Docker, else from git."""
    if commit := os.environ.get("EVAL_GIT_COMMIT", "").strip():
        return {"commit": commit, "dirty": os.environ.get("EVAL_GIT_DIRTY", "").strip() == "1"}
    status = _git("status", "--porcelain")
    return {"commit": _git("rev-parse", "HEAD"), "dirty": bool(status)}


def build_run_record(  # noqa: PLR0913 # pylint: disable=too-many-arguments
    *,
    mode: Mode,
    results: list[QuestionResult],
    state: IndexState,
    dataset: Dataset,
    albert_models: list[str],
    comment: str | None,
) -> dict:
    """Everything needed to reproduce and audit a run."""
    created_at = datetime.now(UTC)
    git = git_meta()
    metrics = compute_metrics(results)
    if mode == "retrieval":
        for scores in metrics.values():
            for name in MULTI_SEARCH_METRICS:
                scores.pop(name, None)
    return {
        "run_id": f"{created_at:%Y%m%dT%H%M%S%fZ}_{(git['commit'] or 'nogit')[:7]}",
        "created_at": created_at.isoformat(),
        "git": git,
        "mode": mode,
        "comment": comment,
        "dataset": dataset.name,
        "settings": {name: getattr(settings, name) for name in SETTINGS},
        "index": state.model_dump(mode="json", exclude={"documents", "digests"}),
        "albert_models": albert_models,
        "metrics": metrics,
        "results": [asdict(result) for result in results],
    }


def save_run(record: dict, runs_dir: Path) -> Path:
    """Write the record to `<runs_dir>/<run_id>.json`."""
    runs_dir.mkdir(parents=True, exist_ok=True)
    path = runs_dir / f"{record['run_id']}.json"
    path.write_text(json.dumps(record, indent=2, ensure_ascii=False), encoding="utf-8")
    return path
