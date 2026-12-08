"""Tests for where the RAG eval keeps its files."""

import importlib
from pathlib import Path

import pytest

from chat.rag_evals import base, storage


@pytest.fixture(name="reload_paths")
def reload_paths_fixture(monkeypatch):
    """Reload the path modules, and restore them from the real env afterwards."""
    yield lambda: (importlib.reload(base), importlib.reload(storage))
    monkeypatch.undo()
    importlib.reload(base)
    importlib.reload(storage)


def test_eval_root_moves_data_runs_and_baselines(reload_paths, monkeypatch, tmp_path):
    """RAG_EVAL_ROOT moves every eval folder; an empty value keeps them next to the code."""
    monkeypatch.setenv("RAG_EVAL_ROOT", str(tmp_path))
    reload_paths()
    assert (base.DATA_DIR, storage.RUNS_DIR, storage.BASELINES_DIR) == (
        tmp_path / "data",
        tmp_path / "runs",
        tmp_path / "baselines",
    )

    monkeypatch.setenv("RAG_EVAL_ROOT", "")
    reload_paths()
    assert base.DATA_DIR == Path(base.__file__).parent / "data"
