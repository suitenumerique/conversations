"""The question sets the retrieval eval can run on."""

from collections.abc import Callable
from pathlib import Path

from django.conf import settings

from chat.agent_rag.document_rag_backends.albert_rag_backend import AlbertRagBackend
from chat.rag_evals import anssi, communes, indexing, service_public
from chat.rag_evals.base import Question

DATASETS = ("anssi", "service-public")
# The communes questions are only asked end to end, so the retrieval eval does not run them.
INDEXED_DATASETS = (*DATASETS, "communes")


def _anssi_guides() -> list[anssi.Guide]:
    return anssi.load_guides(anssi.source_file("jointure-nom-guide.csv"))


def load_questions(name: str) -> list[Question]:
    """The questions of the dataset `name`."""
    if name == "service-public":
        return service_public.load_questions()
    return anssi.load_questions(
        anssi.source_file("questions_avec_verite_terrain.csv"), _anssi_guides()
    )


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
