"""What every retrieval eval dataset shares."""

import hashlib
from collections.abc import Iterable
from dataclasses import dataclass
from pathlib import Path

DATA_DIR = Path(__file__).parent / "data"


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
