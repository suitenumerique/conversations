"""Save eval runs as JSON, resolve them by name, and promote baselines.

Records hold question ids, guide refs and metrics only, never question or
answer text.
"""

import json
import os
import subprocess
from dataclasses import asdict
from datetime import UTC, datetime
from pathlib import Path

from django.conf import settings

from chat.rag_evals.base import EVAL_ROOT, dataset_sha256
from chat.rag_evals.indexing import IndexState
from chat.rag_evals.metrics import QuestionResult, compute_metrics
from chat.rag_evals.search import fetch_model_ids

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
RUNS_DIR = EVAL_ROOT / "runs"
BASELINES_DIR = EVAL_ROOT / "baselines"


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


def build_run_record(
    *,
    results: list[QuestionResult],
    state: IndexState,
    dataset: str,
    comment: str | None,
) -> dict:
    """Everything needed to reproduce, compare and audit a run."""
    created_at = datetime.now(UTC)
    git = git_meta()
    return {
        "run_id": f"{created_at:%Y%m%dT%H%M%S%fZ}_{(git['commit'] or 'nogit')[:7]}",
        "created_at": created_at.isoformat(),
        "git": git,
        "comment": comment,
        "dataset": dataset,
        "settings": {name: getattr(settings, name) for name in SETTINGS},
        "index": state.model_dump(mode="json", exclude={"documents"}),
        "albert_models": fetch_model_ids(),
        "dataset_sha256": dataset_sha256((r.question_id, r.gold_ref) for r in results),
        "metrics": compute_metrics(results),
        "results": [asdict(result) for result in results],
    }


def save_run(record: dict) -> Path:
    """Write the record to `runs/<dataset>/<run_id>.json`."""
    runs_dir = RUNS_DIR / record["dataset"]
    runs_dir.mkdir(parents=True, exist_ok=True)
    path = runs_dir / f"{record['run_id']}.json"
    path.write_text(json.dumps(record, indent=2, ensure_ascii=False))
    return path


def _resolve(ref: str, dataset: str) -> Path:
    if ref.startswith("baseline:"):
        return BASELINES_DIR / f"{ref.removeprefix('baseline:')}.json"
    runs_dir = RUNS_DIR / dataset
    if ref == "latest":
        runs = sorted(runs_dir.glob("*.json"))
        if not runs:
            raise FileNotFoundError(f"No saved run in {runs_dir}")
        return runs[-1]
    return runs_dir / f"{ref}.json"


def load_run(ref: str, dataset: str) -> dict:
    """A run of `dataset` by id or `latest`, or the baseline `baseline:<name>`."""
    return json.loads(_resolve(ref, dataset).read_text())


def promote_baseline(run_ref: str, dataset: str, name: str | None = None) -> Path:
    """Copy a saved run of `dataset` to `baselines/<name>.json`, `name` defaulting to `dataset`."""
    BASELINES_DIR.mkdir(parents=True, exist_ok=True)
    path = BASELINES_DIR / f"{name or dataset}.json"
    path.write_text(_resolve(run_ref, dataset).read_text())
    return path
