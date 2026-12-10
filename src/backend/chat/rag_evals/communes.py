"""Scoped and multi-document questions on look-alike documents, scored without a judge.

The documents are the summary coverage eval's: one invented commune each, with one unique
budget. The questions are generated from them, so each one has an exact expected answer.
"""

import itertools
import random
import re
from dataclasses import dataclass

from chat.rag_evals.coverage import SEED, CoverageDocument, build_documents

CORPUS_SIZE = 50
_MIN_RATIO = 1.1
SCORES = {
    "scoped": ("right_document", "correct", "no_foreign"),
    "precise_fact": ("found", "correct"),
    "list": ("all_found", "all_attributed"),
    "derived": ("result", "ingredients"),
}
_MILLIONS = re.compile(r"(?<![\d.,])(\d+(?:[.,]\d+)?)\s*(?:M\s?€|M\b|millions?\b)")
_PLAIN = re.compile(r"(?<![\d.,])(?:\d{1,3}(?:[ \u00a0\u202f.,']\d{3})+|\d+)(?!\d)")

_SCOPED = (
    "Dans le fichier {name}, quel est le budget de la mesure principale ?",
    "Quel budget le document {name} donne-t-il pour la mesure principale ?",
    "D'après {name}, combien coûte la mesure principale ?",
)
_PRECISE_FACT = (
    "Quel est le budget de la mesure principale du contrat de ville de {communes} ?",
    "Combien coûte la mesure principale prévue à {communes} ?",
    "Quel montant le contrat de ville de {communes} prévoit-il pour sa mesure principale ?",
)
_LIST = (
    "Donne le budget de la mesure principale de {communes}.",
    "Quels sont les budgets de la mesure principale des contrats de ville de {communes} ?",
    "Liste le montant de la mesure principale pour {communes}.",
)
_DIFFERENCE = (
    "De combien d'euros le budget de la mesure principale de {a} dépasse-t-il celui de {b} ?",
    "Quel est l'écart, en euros, entre le budget de la mesure principale de {a} et celui de {b} ?",
)
_TOTAL = (
    "Quel est le budget total de la mesure principale pour {communes} ?",
    "Additionne les budgets de la mesure principale de {communes} : quel total obtiens-tu ?",
)


@dataclass(frozen=True)
class CommuneQuestion:
    """A question, the documents its answer needs, and the expected number of a derived one."""

    id: str
    type: str
    text: str
    refs: tuple[str, ...]
    expected: int | None = None


def documents() -> list[CoverageDocument]:
    """The indexed corpus: the coverage eval's 50 documents."""
    return build_documents(CORPUS_SIZE)


def _join(group: list[CoverageDocument]) -> str:
    communes = [document.commune for document in group]
    return f"{', '.join(communes[:-1])} et {communes[-1]}"


def _far_apart(group: list[CoverageDocument]) -> bool:
    amounts = sorted(document.amount for document in group)
    return all(larger >= smaller * _MIN_RATIO for smaller, larger in itertools.pairwise(amounts))


def _not_a_budget(value: int, corpus: list[CoverageDocument]) -> bool:
    return all(abs(value - document.amount) > document.amount / 100 for document in corpus)


def _group(rng: random.Random, corpus: list[CoverageDocument], size: int, derive=None):
    """Documents whose budgets are far apart, and the derived value when it is no budget."""
    while True:
        group = rng.sample(corpus, size)
        value = derive(group) if derive else None
        if _far_apart(group) and (value is None or _not_a_budget(value, corpus)):
            return group, value


def _difference(group: list[CoverageDocument]) -> int:
    return abs(group[0].amount - group[1].amount)


def _total(group: list[CoverageDocument]) -> int:
    return sum(document.amount for document in group)


def load_questions() -> list[CommuneQuestion]:
    """The same questions on every call."""
    rng = random.Random(SEED)  # noqa: S311
    corpus = documents()
    shuffled = rng.sample(corpus, len(corpus))
    questions = [
        CommuneQuestion(
            f"scoped-{index:02}", "scoped", rng.choice(_SCOPED).format(name=d.name), (d.name,)
        )
        for index, d in enumerate(shuffled[:15], start=1)
    ]
    questions += [
        CommuneQuestion(
            f"precise_fact-{index:02}",
            "precise_fact",
            rng.choice(_PRECISE_FACT).format(communes=d.commune),
            (d.name,),
        )
        for index, d in enumerate(shuffled[15:25], start=1)
    ]
    for index, size in enumerate([2] * 13 + [3] * 12, start=1):
        group, _ = _group(rng, corpus, size)
        text = rng.choice(_LIST).format(communes=_join(group))
        questions.append(
            CommuneQuestion(f"list-{index:02}", "list", text, tuple(d.name for d in group))
        )
    for index, (size, derive) in enumerate([(2, _difference)] * 5 + [(3, _total)] * 5, start=1):
        group, value = _group(rng, corpus, size, derive)
        if derive is _difference:
            larger, smaller = sorted(group, key=lambda d: d.amount, reverse=True)
            text = rng.choice(_DIFFERENCE).format(a=larger.commune, b=smaller.commune)
        else:
            text = rng.choice(_TOTAL).format(communes=_join(group))
        questions.append(
            CommuneQuestion(
                f"derived-{index:02}", "derived", text, tuple(d.name for d in group), value
            )
        )
    return questions


def find_numbers(text: str) -> list[tuple[int, float]]:
    """The position and value of each number of the text, in millions or with any separator.

    A minus sign right before a number makes it negative, so it matches no budget.
    """

    def sign(start: int) -> int:
        return -1 if start and text[start - 1] in "-\u2212" else 1

    millions = [
        (m.start(), m.end(), sign(m.start()) * float(m.group(1).replace(",", ".")) * 1_000_000)
        for m in _MILLIONS.finditer(text)
    ]
    plain = [
        (m.start(), sign(m.start()) * float(re.sub(r"\D", "", m.group())))
        for m in _PLAIN.finditer(text)
        if not any(start <= m.start() < end for start, end, _ in millions)
    ]
    return sorted([(start, value) for start, _, value in millions] + plain)


def _matches(value: float, amount: int) -> bool:
    return abs(value - amount) <= amount / 100


def _mentions(text: str, amount: int) -> bool:
    return any(_matches(value, amount) for _, value in find_numbers(text))


def _attributed(
    group: list[CoverageDocument], corpus: list[CoverageDocument], text: str
) -> set[str]:
    """Documents of `group` whose budget follows the name of their commune, with no other
    commune of the corpus named between."""
    by_commune = {document.commune: document for document in corpus}
    # Longest first, so a commune named inside a longer name is not matched there.
    pattern = "|".join(re.escape(c) for c in sorted(by_commune, key=len, reverse=True))
    names = [(m.start(), m.group()) for m in re.finditer(pattern, text)]
    asked = {document.name for document in group}
    attributed = set()
    for position, value in find_numbers(text):
        named_before = [name for start, name in names if start < position]
        if not named_before:
            continue
        document = by_commune[named_before[-1]]
        if document.name in asked and _matches(value, document.amount):
            attributed.add(document.name)
    return attributed


def score(
    question: CommuneQuestion,
    answer: str,
    scoped_refs: set[str],
    passages: list[tuple[str, str]],
) -> dict[str, bool]:
    """The checks of the question's type, as named in `SCORES`.

    `scoped_refs` are the documents a search was restricted to, and `passages` the
    (document, text) of every chunk the searches returned.
    """
    corpus = {document.name: document for document in documents()}
    needed = [corpus[ref] for ref in question.refs]
    returned = {ref for ref, _ in passages}
    if question.type == "scoped":
        (document,) = needed
        numbers = [value for _, value in find_numbers(answer)]
        return {
            "right_document": document.name in scoped_refs,
            "correct": _mentions(answer, document.amount),
            "no_foreign": not any(
                _matches(value, other.amount) and not _matches(value, document.amount)
                for value in numbers
                for other in corpus.values()
            ),
        }
    if question.type == "precise_fact":
        (document,) = needed
        return {"found": document.name in returned, "correct": _mentions(answer, document.amount)}
    if question.type == "list":
        return {
            "all_found": set(question.refs) <= returned,
            "all_attributed": _attributed(needed, list(corpus.values()), answer)
            == set(question.refs),
        }
    searched = "\n".join(text for _, text in passages)
    return {
        "result": _mentions(answer, question.expected),
        "ingredients": all(
            _mentions(answer, d.amount) or _mentions(searched, d.amount) for d in needed
        ),
    }
