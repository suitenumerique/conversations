"""Load the ANSSI "Mes Questions Cyber" Q/A set used by the retrieval eval."""

import csv
import io
import json
from dataclasses import dataclass, replace
from pathlib import Path

import httpx

from chat.rag_evals.base import DATA_DIR, Question

SOURCE_DIR = DATA_DIR / "source"
EXTRA_QUESTIONS = Path(__file__).parent / "anssi_extra_questions.json"
SOURCE_COMMIT = "d741be1b78b023be260f3d11088eda3bc33c6565"
SOURCE_URL = (
    "https://raw.githubusercontent.com/betagouv/anssi-recommandations-cyber-data/"
    f"{SOURCE_COMMIT}/donnees"
)

# The URLs in the upstream CSV are dead: the guides moved here under the same file name,
# except the ones below. GSNC only opens in a browser: its link is for the indexer's error.
GUIDES_URL = "https://messervices.cyber.gouv.fr/documents-guides"
MOVED_GUIDES = {
    "GSAU": f"{GUIDES_URL}/anssi_fondamentaux_sauvegarde_systemes_dinformation_v1.1.pdf",
    "GSNC": "https://cyber.gouv.fr/documents/388/secnumcloud-referentiel-exigences-v3.2.pdf",
}

# GHOM is obsolete upstream; the Albert team drops it too, leaving 196 questions.
EXCLUDED_GUIDES = frozenset({"GHOM"})


@dataclass(frozen=True)
class Guide:
    """An ANSSI guide, the gold document of its questions."""

    ref: str
    name: str
    url: str


def source_file(name: str) -> Path:
    """An upstream CSV at the pinned commit, downloaded on first use."""
    path = SOURCE_DIR / name
    if not path.exists():
        response = httpx.get(f"{SOURCE_URL}/{name}", timeout=60)
        response.raise_for_status()
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(response.content)
    return path


def _guide_url(ref: str, upstream_url: str) -> str:
    return MOVED_GUIDES.get(ref) or f"{GUIDES_URL}/{upstream_url.rsplit('/', 1)[-1]}"


def _read_rows(path: Path) -> list[dict[str, str]]:
    """Rows of a source CSV, skipping the leading `#` disclaimer lines."""
    lines = path.read_text(encoding="utf-8-sig").splitlines(keepends=True)
    while lines and lines[0].startswith("#"):
        lines.pop(0)
    return list(csv.DictReader(io.StringIO("".join(lines))))


def load_guides(path: Path) -> list[Guide]:
    """Guides from `jointure-nom-guide.csv`, without the excluded ones."""
    return [
        Guide(
            ref=row["REF"].strip(),
            name=row["Nom"].strip(),
            url=_guide_url(row["REF"].strip(), row["URL"].strip()),
        )
        for row in _read_rows(path)
        if row["REF"].strip() not in EXCLUDED_GUIDES
    ]


def load_questions(path: Path, guides: list[Guide]) -> list[Question]:
    """Questions from `questions_avec_verite_terrain.csv` whose gold guide is in `guides`.

    Upstream column names are misleading: `Question type` holds the question
    text and `Tags` holds its type (`Usuelle` or `Complexe`).
    """
    refs = {guide.ref for guide in guides}
    return [
        Question(
            id=row["REF Question"].strip(),
            text=row["Question type"].strip(),
            gold_ref=row["REF Guide"].strip(),
            type=row["Tags"].strip(),
            expected_answer=row["Réponse envisagée"].strip(),
            page=row["Numéro page (lecteur)"].strip(),
        )
        for row in _read_rows(path)
        if row["REF Guide"].strip() in refs
    ]


def load_extra_questions(questions: list[Question]) -> list[Question]:
    """Our questions the guides don't answer, and our follow-ups of ANSSI questions.

    A follow-up has the gold guide and answer of its `target`, an ANSSI question it
    rephrases so that it only makes sense after `previous`.
    """
    extra = json.loads(EXTRA_QUESTIONS.read_text())
    by_id = {question.id: question for question in questions}
    return [
        Question(
            id=case["id"],
            text=case["text"],
            gold_ref="",
            type="no_answer",
            expected_answer="",
            page="",
        )
        for case in extra["no_answer"]
    ] + [
        replace(
            by_id[case["target"]],
            id=case["id"],
            text=case["text"],
            type="follow_up",
            previous=by_id[case["previous"]],
        )
        for case in extra["follow_up"]
    ]
