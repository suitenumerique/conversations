"""Index an eval corpus once into a persistent Albert collection."""

import shutil
import time
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path

from django.conf import settings

import httpx
import structlog
from pydantic import BaseModel

from chat.agent_rag.document_rag_backends.albert_rag_backend import AlbertRagBackend
from chat.agent_rag.indexing import _is_transient_rag_error
from chat.rag_evals.anssi import Guide
from chat.rag_evals.base import DATA_DIR
from chat.rag_evals.search import fetch_model_ids

logger = structlog.get_logger(__name__)

PDF_MIME_TYPE = "application/pdf"


class IndexState(BaseModel):
    """What was indexed where, so runs can detect a changed index."""

    index_name: str
    collection_id: str
    documents: dict[str, str]
    parser: str
    indexed_at: datetime
    albert_models: list[str]


def _state_path(index_name: str) -> Path:
    return DATA_DIR / "state" / f"{index_name}.json"


def _download(guide: Guide, corpus_dir: Path) -> bytes:
    """The guide's PDF, downloaded on first use.

    Moved guides redirect to an HTML page, which the parser would index as is.
    """
    path = corpus_dir / f"{guide.ref}.pdf"
    if not path.exists():
        try:
            response = httpx.get(guide.url, follow_redirects=True, timeout=60)
            response.raise_for_status()
        except httpx.HTTPError as error:
            raise ValueError(f"{guide.ref}: {error}, put the guide at {path}") from error
        if not response.content.startswith(b"%PDF"):
            raise ValueError(
                f"{guide.ref}: {guide.url} did not return a PDF, put the guide at {path}"
            )
        corpus_dir.mkdir(parents=True, exist_ok=True)
        path.write_bytes(response.content)
    return path.read_bytes()


def parse_guides(
    backend: AlbertRagBackend, guides: list[Guide], corpus_dir: Path, parsed_dir: Path
) -> dict[str, str]:
    """Each guide's PDF parsed with the production parser, by ref.

    A guide already parsed into `parsed_dir` is not parsed again, as OCR is slow and paid.
    """
    markdowns = {}
    for guide in guides:
        path = parsed_dir / f"{guide.ref}.md"
        if not path.exists():
            pdf = _download(guide, corpus_dir)
            # The parser picks its PDF converter from the file extension, as for an upload.
            path.write_text(backend.parse_document(f"{guide.ref}.pdf", PDF_MIME_TYPE, pdf))
        markdowns[guide.ref] = path.read_text()
    return markdowns


def _store(backend: AlbertRagBackend, ref: str, markdown: str) -> str:
    """Store a document, retrying transient Albert errors as production does."""
    attempts = settings.RAG_STORE_MAX_ATTEMPTS
    for attempt in range(1, attempts + 1):
        try:
            return backend.store_document(ref, markdown)
        except httpx.HTTPError as error:
            if attempt == attempts or not _is_transient_rag_error(error):
                raise
            logger.warning("rag_eval_store_retrying", ref=ref, attempt=attempt)
            time.sleep(settings.RAG_STORE_RETRY_DELAY_SECONDS)
    raise AssertionError("unreachable: the loop returns or raises")


def index_corpus(
    index_name: str,
    load_documents: Callable[[AlbertRagBackend, Path], dict[str, str]],
    parser: str,
) -> IndexState:
    """Store each document's Markdown under its ref in a new collection.

    Documents are all loaded first, and the collection is deleted when one cannot
    be stored, so a failure does not leave a half-filled collection. The Markdown
    is kept in `data/parsed/<index>/` to inspect parsing issues, and reused by the
    next indexing under the same name and parser.
    """
    state_path = _state_path(index_name)
    if state_path.exists():
        raise FileExistsError(
            f"{state_path} already exists: delete it, or pick another --index-name"
        )

    backend = AlbertRagBackend()
    parsed_dir = DATA_DIR / "parsed" / index_name
    parser_file = parsed_dir / ".parser"
    if parsed_dir.exists() and (not parser_file.exists() or parser_file.read_text() != parser):
        shutil.rmtree(parsed_dir)
    parsed_dir.mkdir(parents=True, exist_ok=True)
    parser_file.write_text(parser)
    markdowns = load_documents(backend, parsed_dir)
    for ref, markdown in markdowns.items():
        (parsed_dir / f"{ref}.md").write_text(markdown)

    albert_models = fetch_model_ids()
    backend.create_collection(f"rag-eval-{index_name}", description="RAG retrieval eval corpus")
    documents = {}
    try:
        for ref, markdown in markdowns.items():
            documents[ref] = _store(backend, ref, markdown)
            logger.info("rag_eval_document_indexed", ref=ref, chars=len(markdown))
    except BaseException:  # Ctrl-C included: indexing is long
        backend.delete_collection()
        raise

    state = IndexState(
        index_name=index_name,
        collection_id=backend.collection_id,
        documents=documents,
        parser=parser,
        indexed_at=datetime.now(UTC),
        albert_models=albert_models,
    )
    state_path.parent.mkdir(parents=True, exist_ok=True)
    state_path.write_text(state.model_dump_json(indent=2))
    return state


def load_state(index_name: str) -> IndexState:
    """The state written by `index_corpus`."""
    return IndexState.model_validate_json(_state_path(index_name).read_text())
