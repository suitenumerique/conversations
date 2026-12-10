"""What every retrieval eval dataset shares."""

import hashlib
import os
from collections.abc import Iterable
from dataclasses import dataclass
from pathlib import Path

# Holds data/, runs/ and baselines/: next to the code, unless RAG_EVAL_ROOT moves them.
EVAL_ROOT = Path(os.environ.get("RAG_EVAL_ROOT") or Path(__file__).parent)
DATA_DIR = EVAL_ROOT / "data"


@dataclass(frozen=True)
class Question:
    """A question whose gold document is `gold_ref`.

    `previous` is the question of the conversation's first turn, when this one follows it up.
    """

    id: str
    text: str
    gold_ref: str
    type: str
    expected_answer: str
    page: str
    previous: Question | None = None


def dataset_sha256(pairs: Iterable[tuple[str, str]]) -> str:
    """Fingerprint of a question set from its (question id, gold ref) pairs, order-independent."""
    return hashlib.sha256(repr(sorted(pairs)).encode()).hexdigest()
