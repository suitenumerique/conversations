"""Score whether the agent's searches returned the spans that answer a question.

An expected span is text quoted from a gold document, not chunk ids, so it stays valid
when the chunking changes. Only a chunk of that document can hold it. It is compared as
runs of words, without case, accents, markup or hyphenation: what parsing and chunking
change. Runs also found elsewhere in the document, such as a heading repeated in the
table of contents, are left out: a chunk holding them may not answer.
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
    """The runs of `size` words of one expected span found once in its parsed document."""

    document: str
    runs: frozenset[Run]
    size: int


@dataclass(frozen=True)
class ExpectedSpans:
    """A question's expected spans, all needed to answer, the lowest share of a span's
    runs found in its parsed document (a lost span is not retrieved), and all the documents
    the question needs, also those without spans."""

    spans: tuple[Span, ...]
    parsed: float
    documents: frozenset[str]


def _words(text: str) -> list[str]:
    # NFKD does not split these French ligatures: "œuvre" would read "uvre".
    unligatured = text.lower().replace("œ", "oe").replace("æ", "ae")
    decomposed = unicodedata.normalize("NFKD", unligatured)
    plain = "".join(char for char in decomposed if not unicodedata.combining(char))
    visible = re.sub(r"\[([^\]]*)\]\([^)]*\)", r"\1", plain)
    joined = re.sub(r"(?<=[a-z0-9])-(?=[a-z0-9])", "", re.sub(r"-\s*\n\s*", "", visible))
    return re.findall(r"[a-z0-9]+", joined)


def _runs(text: str, size: int) -> Counter[Run]:
    words = _words(text)
    return Counter(tuple(words[start : start + size]) for start in range(len(words) - size + 1))


def load_spans(questions: list[Question], parsed_dir: Path) -> dict[str, ExpectedSpans]:
    """The expected spans of each question that has some, by id, each looked up in its
    own document's Markdown in `parsed_dir`."""
    documents: dict[str, str] = {}
    loaded = {}
    for question in questions:
        spans, shares = [], []
        for source in question.sources:
            if not source.expected_spans:
                continue
            if source.document not in documents:
                path = parsed_dir / f"{source.document}.md"
                try:
                    documents[source.document] = path.read_text(encoding="utf-8")
                except FileNotFoundError as error:
                    # The index state refuses indexing again under the same name.
                    raise ValueError(
                        f"{path} is missing: index the dataset again under another --index-name "
                        "and run with that name"
                    ) from error
            for text in source.expected_spans:
                size = min(RUN_WORDS, len(_words(text)))
                if not size:
                    continue
                expected = set(_runs(text, size))
                in_document = _runs(documents[source.document], size)
                quoted = {run for run in expected if run in in_document}
                once = frozenset(run for run in quoted if in_document[run] == 1)
                spans.append(Span(source.document, once, size))
                shares.append(len(quoted) / len(expected))
        if shares:
            needed = frozenset(source.document for source in question.sources)
            loaded[question.id] = ExpectedSpans(tuple(spans), min(shares), needed)
    return loaded


def _match(spans: list[Span], document: str, content: str) -> tuple[list[set[Run]], bool]:
    """The runs of each span in a chunk of `document`, and whether the chunk holds one of
    the spans: it has most of the span, or most of the chunk is the span (a long span is
    cut into chunks that each have little of it)."""
    found, holds = [], False
    for span in spans:
        if span.document != document:
            found.append(set())
            continue
        runs = set(_runs(content, span.size))
        shared = span.runs & runs
        found.append(shared)
        holds |= (
            len(shared) >= MIN_SHARE * len(span.runs) or len(shared) >= MIN_SHARE * len(runs) > 0
        )
    return found, holds


def _recall(spans: list[Span], chunks: list[list[set[Run]]]) -> float:
    """The share of the runs of all the spans found in `chunks`."""
    found = sum(
        len(set().union(*(chunk[index] for chunk in chunks))) for index in range(len(spans))
    )
    return found / sum(len(span.runs) for span in spans)


def span_scores(expected: ExpectedSpans, searches: list["Search"]) -> dict[str, float]:
    """`parsed`, then, for spans found in the parsed document, `span_recall@k` (the share
    of the spans in the first k chunks of the first search), `span_recall` (in any
    chunk), `span_mrr` (1 / rank of the first chunk holding a span in the first search),
    and the Albert scores of the best chunk holding a span and of the best other chunk
    of the first search. `span_mrr` and the score of the other chunk are left out when a
    needed document has no span to look for: its chunks may be relevant."""
    scores = {"parsed": expected.parsed}
    spans = [span for span in expected.spans if span.runs]
    # The parser lost them, or they are not quoted from the document; or nothing was searched.
    if expected.parsed < MIN_SHARE or not spans or not searches:
        return scores
    chunks = [
        [_match(spans, *chunk) for chunk in zip(search.refs, search.contents, strict=True)]
        for search in searches
    ]
    first = chunks[0]
    for k in ks():
        scores[f"span_recall@{k}"] = _recall(spans, [found for found, _ in first[:k]])
    scores["span_recall"] = _recall(spans, [found for search in chunks for found, _ in search])
    holds = [held for _, held in first]
    all_have_spans = expected.documents == {span.document for span in spans}
    if all_have_spans:
        rank = next((position for position, held in enumerate(holds, 1) if held), None)
        scores["span_mrr"] = 1 / rank if rank else 0.0
    first_scores = searches[0].scores
    relevant = [score for score, held in zip(first_scores, holds, strict=True) if held]
    irrelevant = [score for score, held in zip(first_scores, holds, strict=True) if not held]
    if relevant:
        scores["relevant_score"] = max(relevant)
    if irrelevant and all_have_spans:
        scores["irrelevant_score"] = max(irrelevant)
    return scores
