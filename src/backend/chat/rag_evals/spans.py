"""Score whether the agent's searches returned the span that answers a question.

The expected span is text quoted from the gold document, not chunk ids, so it stays
valid when the chunking changes. It is compared as runs of words, without case, accents,
markup or hyphenation: what parsing and chunking change. Runs also found elsewhere in
the document, such as a heading repeated in the table of contents, are left out: a chunk
holding them may not answer.
"""

import re
import unicodedata
from collections import Counter
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING

from chat.rag_evals.dataset import Question
from chat.rag_evals.metrics import MIN_SHARE, ks

if TYPE_CHECKING:
    from chat.rag_evals.agent_run import Search

RUN_WORDS = 5

type Run = tuple[str, ...]


@dataclass(frozen=True)
class Span:
    """The runs of `size` words of a question's expected span found once in its parsed
    document, and the share of the span's runs found there at all."""

    runs: frozenset[Run]
    size: int
    parsed: float


def _words(text: str) -> list[str]:
    decomposed = unicodedata.normalize("NFKD", text.lower())
    plain = "".join(char for char in decomposed if not unicodedata.combining(char))
    visible = re.sub(r"\[([^\]]*)\]\([^)]*\)", r"\1", plain)
    joined = re.sub(r"(?<=[a-z0-9])-(?=[a-z0-9])", "", re.sub(r"-\s*\n\s*", "", visible))
    return re.findall(r"[a-z0-9]+", joined)


def _runs(text: str, size: int) -> Counter[Run]:
    words = _words(text)
    return Counter(tuple(words[start : start + size]) for start in range(len(words) - size + 1))


def load_spans(questions: list[Question], parsed_dir: Path) -> dict[str, Span]:
    """The span of each question with an expected span, by id, looked up in its
    document's Markdown in `parsed_dir`."""
    documents: dict[str, str] = {}
    spans = {}
    for question in questions:
        if not question.expected_span:
            continue
        if question.document not in documents:
            path = parsed_dir / f"{question.document}.md"
            try:
                documents[question.document] = path.read_text(encoding="utf-8")
            except FileNotFoundError as error:
                # The index state refuses indexing again under the same name.
                raise ValueError(
                    f"{path} is missing: index the dataset again under another --index-name "
                    "and run with that name"
                ) from error
        size = min(RUN_WORDS, len(_words(question.expected_span)))
        if not size:
            continue
        expected = set(_runs(question.expected_span, size))
        in_document = _runs(documents[question.document], size)
        quoted = {run for run in expected if run in in_document}
        spans[question.id] = Span(
            runs=frozenset(run for run in quoted if in_document[run] == 1),
            size=size,
            parsed=len(quoted) / len(expected),
        )
    return spans


def span_scores(span: Span, searches: list["Search"]) -> dict[str, float]:
    """`parsed`, then, for a span found in the parsed document, `span_recall@k` (the
    share of the span in the first k chunks of the first search), `span_recall` (in
    any chunk), `span_mrr` (1 / rank of the first chunk holding it in the first search),
    and the Albert scores of the best chunk holding it and of the best other chunk of the
    first search. A chunk holds the span when it has most of the span, or when most
    of the chunk is the span: a long span is cut into chunks that each have little
    of it."""
    scores = {"parsed": span.parsed}
    # The parser lost it, or it is not quoted from the document; or nothing was searched.
    if span.parsed < MIN_SHARE or not span.runs or not searches:
        return scores
    chunk_runs = [
        [set(_runs(content, span.size)) for content in search.contents] for search in searches
    ]
    found = [[span.runs & runs for runs in search] for search in chunk_runs]
    first = found[0] if found else []
    for k in ks():
        scores[f"span_recall@{k}"] = len(set().union(*first[:k])) / len(span.runs)
    every_chunk = [chunk for search in found for chunk in search]
    scores["span_recall"] = len(set().union(*every_chunk)) / len(span.runs)
    holds = [
        len(chunk) >= MIN_SHARE * len(span.runs) or len(chunk) >= MIN_SHARE * len(runs) > 0
        for chunk, runs in zip(first, chunk_runs[0] if chunk_runs else [], strict=True)
    ]
    rank = next((position for position, held in enumerate(holds, 1) if held), None)
    scores["span_mrr"] = 1 / rank if rank else 0.0
    first_scores = searches[0].scores if searches else []
    relevant = [score for score, held in zip(first_scores, holds, strict=True) if held]
    irrelevant = [score for score, held in zip(first_scores, holds, strict=True) if not held]
    if relevant:
        scores["relevant_score"] = max(relevant)
    if irrelevant:
        scores["irrelevant_score"] = max(irrelevant)
    return scores
