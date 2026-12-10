"""Score whether the search returned the passage that answers a question.

The ANSSI expected answers are mostly quoted from the guides, so the gold
passage is the answer's word sequences that are in the parsed guide. It is
text, not chunk ids, so it stays valid when the chunking changes. Sequences
found more than once in the guide, such as a heading also in the table of
contents, are left out: a chunk holding them may not answer.
"""

import re
import unicodedata
from collections import Counter

from chat.rag_evals.base import DATA_DIR, Question
from chat.rag_evals.metrics import KS

SEQUENCE_WORDS = 5
# Below this share of the answer's sequences in the guide, the answer is a paraphrase
# or the parser lost the passage: there is nothing to look for in the chunks.
MIN_QUOTED = 0.5

type Passage = set[tuple[str, ...]]


def _sequence_counts(text: str) -> Counter[tuple[str, ...]]:
    """Each run of SEQUENCE_WORDS words, without case, accents, markup or hyphenation."""
    decomposed = unicodedata.normalize("NFKD", text.lower())
    plain = "".join(char for char in decomposed if not unicodedata.combining(char))
    words = re.findall(r"[a-z0-9]+", re.sub(r"-\s*\n\s*", "", plain))
    return Counter(
        tuple(words[start : start + SEQUENCE_WORDS])
        for start in range(len(words) - SEQUENCE_WORDS + 1)
    )


def word_sequences(text: str) -> Passage:
    """Every run of SEQUENCE_WORDS words, without case, accents, markup or hyphenation."""
    return set(_sequence_counts(text))


def load_gold_passages(questions: list[Question], index_name: str) -> dict[str, Passage]:
    """The gold passage of each question whose answer is quoted from its document, by id."""
    documents: dict[str, Counter[tuple[str, ...]]] = {}
    passages = {}
    for question in questions:
        answer = word_sequences(question.expected_answer)
        if not answer:
            continue
        ref = question.gold_ref
        if ref not in documents:
            path = DATA_DIR / "parsed" / index_name / f"{ref}.md"
            documents[ref] = _sequence_counts(path.read_text())
        quoted = {sequence for sequence in answer if sequence in documents[ref]}
        unique = {sequence for sequence in quoted if documents[ref][sequence] == 1}
        if len(quoted) / len(answer) >= MIN_QUOTED and unique:
            passages[question.id] = unique
    return passages


def passage_recalls(
    passage: Passage, chunks: list[str], first_search: int | None = None
) -> dict[str, float]:
    """passage@k for each k, the share of the passage found in the first k chunks of the
    first search (its `first_search` chunks, all when None), and passage_found, the share
    found in any chunk."""
    sequences = [word_sequences(chunk) for chunk in chunks]
    first = sequences[:first_search]
    recalls = {f"passage@{k}": len(passage & set().union(*first[:k])) / len(passage) for k in KS}
    recalls["passage_found"] = len(passage & set().union(*sequences)) / len(passage)
    return recalls
