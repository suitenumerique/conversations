"""Load the Service-Public.fr Q/A set: editors' questions over the site's pages.

The pages come from DINUM's `AgentPublic/service-public` dataset (Licence
Ouverte 2.0). Each page lists related questions, and most of them are the
title of a "Questions ? Réponses !" page. Such a question is kept, with its
page as gold, and pages are indexed without their title so that the search
has to find the page that answers it, not the one whose title matches.
"""

import json
import random
from pathlib import Path

import httpx
import pandas as pd

from chat.rag_evals.base import DATA_DIR, Question

SNAPSHOT = "20261114"
SNAPSHOT_URL = (
    "https://huggingface.co/datasets/AgentPublic/service-public/resolve/main/data/"
    f"service-public-{SNAPSHOT}/service_public_part_0.parquet"
)
SNAPSHOT_PATH = DATA_DIR / "service-public" / f"sp-{SNAPSHOT}.parquet"
SAMPLE_SIZE = 300
COLUMNS = [
    "doc_id",
    "chunk_index",
    "title",
    "introduction",
    "text",
    "audience",
    "related_questions",
]


def _snapshot() -> Path:
    """The pinned snapshot, downloaded on first use."""
    if not SNAPSHOT_PATH.exists():
        SNAPSHOT_PATH.parent.mkdir(parents=True, exist_ok=True)
        partial = SNAPSHOT_PATH.with_suffix(".part")
        with httpx.stream("GET", SNAPSHOT_URL, follow_redirects=True, timeout=300) as response:
            response.raise_for_status()
            with partial.open("wb") as file:
                for chunk in response.iter_bytes():
                    file.write(chunk)
        partial.rename(SNAPSHOT_PATH)
    return SNAPSHOT_PATH


def _pages() -> pd.DataFrame:
    """One row per page, its chunks' text joined in order."""
    chunks = pd.read_parquet(_snapshot(), columns=COLUMNS).sort_values(["doc_id", "chunk_index"])
    return chunks.groupby("doc_id", sort=True).agg(
        title=("title", "first"),
        introduction=("introduction", "first"),
        text=("text", list),
        audience=("audience", "first"),
        related_questions=("related_questions", "first"),
    )


def _body(page) -> str:
    return "\n\n".join(part for part in [page.introduction, *page.text] if part)


def load_pages() -> dict[str, str]:
    """Each page's introduction and text, without its title, by page id."""
    return {doc_id: _body(page) for doc_id, page in _pages().iterrows()}


def load_questions(sample_size: int = SAMPLE_SIZE) -> list[Question]:
    """A fixed sample of the questions that are a page's title and appear in no page body."""
    pages = _pages()
    corpus = "\n\0".join(_body(page) for _, page in pages.iterrows())
    linked = {
        link["sid"]: link["question"].strip()
        for raw in pages["related_questions"]
        for link in json.loads(raw or "[]")
    }
    questions = [
        Question(
            id=doc_id,
            text=text,
            gold_ref=doc_id,
            type=pages.at[doc_id, "audience"],
            expected_answer="",
            page="",
        )
        for doc_id, text in sorted(linked.items())
        if doc_id in pages.index
        and pages.at[doc_id, "title"].strip() == text
        and text not in corpus
    ]
    sample = random.Random(0).sample(questions, min(sample_size, len(questions)))  # noqa: S311
    return sorted(sample, key=lambda question: question.id)
