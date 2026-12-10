"""The question sets the RAG eval can run on."""

from collections.abc import Callable, Iterable
from pathlib import Path

from django.conf import settings

from chat.agent_rag.document_rag_backends.albert_rag_backend import AlbertRagBackend
from chat.rag_evals import anssi, communes, indexing, service_public
from chat.rag_evals.base import Question
from chat.rag_evals.communes import CommuneQuestion

DATASETS = ("anssi", "service-public", "communes")


def _anssi_guides() -> list[anssi.Guide]:
    return anssi.load_guides(anssi.source_file("jointure-nom-guide.csv"))


def load_questions(name: str) -> list[Question] | list[CommuneQuestion]:
    """The questions of the dataset `name`: for `anssi`, ANSSI's and ours."""
    if name == "service-public":
        return service_public.load_questions()
    if name == "communes":
        return communes.load_questions()
    questions = anssi.load_questions(
        anssi.source_file("questions_avec_verite_terrain.csv"), _anssi_guides()
    )
    return questions + anssi.load_extra_questions(questions)


def file_names(name: str, refs: Iterable[str]) -> dict[str, str]:
    """The file name each indexed document is attached under, by ref.

    Service-Public pages are named after their id: their title is the question.
    """
    if name == "anssi":
        return {guide.ref: guide.url.rsplit("/", 1)[-1] for guide in _anssi_guides()}
    if name == "service-public":
        return {ref: f"{ref}.html" for ref in refs}
    return {ref: ref for ref in refs}


def document_loader(
    name: str,
) -> tuple[Callable[[AlbertRagBackend, Path], dict[str, str]], str]:
    """How to get the dataset's documents as Markdown by ref, and the parser it uses."""
    if name == "communes":
        return (
            lambda _backend, _parsed_dir: {d.name: d.text for d in communes.documents()}
        ), "none (synthetic Markdown)"
    if name == "service-public":
        return (
            lambda _backend, _parsed_dir: service_public.load_pages()
        ), "none (Service-Public page text)"
    guides = _anssi_guides()
    return (
        lambda backend, parsed_dir: indexing.parse_guides(
            backend, guides, indexing.DATA_DIR / "corpus", parsed_dir
        ),
        settings.RAG_DOCUMENT_PARSER,
    )
