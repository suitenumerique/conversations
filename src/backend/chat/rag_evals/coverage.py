"""Measure how many documents survive the summary of many documents.

Each synthetic document is about one invented commune and gives one unique budget.
The production `summarize_documents` is asked for the budget of every commune, so
counting the communes and exact budgets left after its stages needs no judge.
"""

import random
import re
import time
from dataclasses import dataclass
from types import SimpleNamespace
from unittest import mock

from pydantic_ai.exceptions import ModelRetry
from pydantic_ai.usage import RunUsage

from chat.tools import document_summarize

INSTRUCTIONS = "Pour chaque commune, donne le budget exact en euros de sa mesure principale."
SEED = 0

_TOWNS = (
    "Bralvec Cormude Dresnay Fauvrin Gelzac Hourvic Jarmelle Kerdoux Lanvrey Mordize "
    "Nauvrac Ostrelle Pruvins Quelmes Rostagne Sauvrille Trelmont Urvezac Vandrise Yvrelle"
).split()
_RIVERS = (
    "Albrune Belorne Cendre Dauve Esquelle Folvre Grisane Hurmoise Islette Jouvre "
    "Lorvane Meurvre Nivolle Orvanche Palude Revoise Sormelle Tarvine Ulmoise Vezonne"
).split()
_AMOUNT = re.compile(r"(?<!\d)(?:\d{7}|\d(?:[\s.,']\d{3}){2})(?!\d)")

_TEMPLATE = """# Contrat de ville de {commune}

## Contexte
La commune de {commune} a signé ce contrat avec l'État et ses partenaires. Le diagnostic, mené \
avec les habitants, relève un accès inégal aux services publics, un bâti ancien et une offre \
de transport limitée le soir. Les associations locales demandent des financements plus stables.

## Axes d'intervention
Le contrat retient trois axes : l'emploi des jeunes, la rénovation des espaces publics et \
l'accompagnement à la scolarité. Chaque axe est suivi par un comité qui se réunit deux fois par an \
et publie un bilan accessible aux habitants.

## Mesure principale
La mesure principale est la rénovation de la maison de quartier. Le budget de la mesure pour \
{commune} est de {amount} euros, répartis entre la commune et ses partenaires.

## Suivi
Une évaluation à mi-parcours mesure la fréquentation des équipements et la satisfaction des \
habitants. Ses conclusions servent à ajuster les actions des années suivantes.
"""


@dataclass(frozen=True)
class CoverageDocument:
    """A synthetic document and the only budget it gives."""

    name: str
    commune: str
    amount: int
    text: str


@dataclass(frozen=True)
class CoverageRun:
    """Documents left at each stage (None when the stage was not reached), and the cost.

    `named` counts the communes in the summary. The others count exact budgets: after the
    chunk stage, in the summary, and in the summary next to the right commune.
    """

    after_chunks: int | None
    named: int | None
    in_summary: int | None
    attributed: int | None
    error: str | None
    usage: RunUsage
    seconds: float


def build_documents(count: int) -> list[CoverageDocument]:
    """The same `count` documents on every call."""
    rng = random.Random(SEED)  # noqa: S311
    communes = rng.sample([f"{town}-sur-{river}" for town in _TOWNS for river in _RIVERS], count)
    amounts = rng.sample(range(1_000_000, 10_000_000), count)
    return [
        CoverageDocument(
            name=f"contrat-{index:03}.md",
            commune=commune,
            amount=amount,
            text=_TEMPLATE.format(commune=commune, amount=f"{amount:,}".replace(",", " ")),
        )
        for index, (commune, amount) in enumerate(zip(communes, amounts, strict=True), start=1)
    ]


def find_amounts(text: str) -> dict[int, int]:
    """Each 7-digit amount of the text, however its thousands are separated, and its position."""
    return {int(re.sub(r"\D", "", m.group())): m.start() for m in _AMOUNT.finditer(text)}


def count_attributed(documents: list[CoverageDocument], text: str) -> int:
    """Documents whose budget follows the name of their commune, with no other one between."""
    communes = {document.commune: document.amount for document in documents}
    names = [(m.start(), m.group()) for m in re.finditer("|".join(communes), text)]
    attributed = set()
    for amount, position in find_amounts(text).items():
        named_before = [name for start, name in names if start < position]
        if named_before and communes[named_before[-1]] == amount:
            attributed.add(amount)
    return len(attributed)


async def run_coverage(documents: list[CoverageDocument]) -> CoverageRun:
    """Summarize the documents as production does and count the budgets left at each stage."""
    usage = RunUsage()
    chunk_summaries = []
    summarize_chunks = document_summarize._summarize_documents_chunks  # noqa: SLF001 # pylint: disable=protected-access

    async def record_chunks(*args):
        chunk_summaries.extend(await summarize_chunks(*args))
        return chunk_summaries

    summary = error = None
    started_at = time.monotonic()
    with mock.patch.object(document_summarize, "_summarize_documents_chunks", record_chunks):
        try:
            summary = await document_summarize.summarize_documents(
                [(document.name, document.text) for document in documents],
                instructions=INSTRUCTIONS,
                ctx=SimpleNamespace(usage=usage),
            )
        except ModelRetry as exc:
            error = type(exc.__cause__ or exc).__name__

    return CoverageRun(
        after_chunks=sum(
            document.amount in find_amounts("\n".join(summaries))
            for document, summaries in zip(documents, chunk_summaries, strict=True)
        )
        if chunk_summaries
        else None,
        named=None
        if summary is None
        else sum(document.commune in summary for document in documents),
        in_summary=None
        if summary is None
        else sum(document.amount in find_amounts(summary) for document in documents),
        attributed=None if summary is None else count_attributed(documents, summary),
        error=error,
        usage=usage,
        seconds=time.monotonic() - started_at,
    )
