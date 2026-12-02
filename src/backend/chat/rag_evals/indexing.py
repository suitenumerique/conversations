"""Index an eval corpus once into a persistent Albert collection."""

from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path

import httpx
import structlog
from pydantic import BaseModel

from chat.agent_rag.document_rag_backends.albert_rag_backend import AlbertRagBackend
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
    backend: AlbertRagBackend, guides: list[Guide], corpus_dir: Path
) -> dict[str, str]:
    """Each guide's PDF parsed with the production parser, by ref."""
    markdowns = {}
    for guide in guides:
        pdf = _download(guide, corpus_dir)
        # The parser picks its PDF converter from the file extension, as for an upload.
        markdowns[guide.ref] = backend.parse_document(f"{guide.ref}.pdf", PDF_MIME_TYPE, pdf)
    return markdowns


def index_corpus(
    index_name: str,
    load_documents: Callable[[AlbertRagBackend], dict[str, str]],
    parser: str,
) -> IndexState:
    """Store each document's Markdown under its ref in a new collection.

    Documents are all loaded first, and the collection is deleted when one cannot
    be stored, so a failure does not leave a half-filled collection. The Markdown
    is kept next to the state file to inspect parsing issues.
    """
    state_path = _state_path(index_name)
    if state_path.exists():
        raise FileExistsError(
            f"{state_path} already exists: delete it, or pick another --index-name"
        )

    backend = AlbertRagBackend()
    markdowns = load_documents(backend)
    parsed_dir = DATA_DIR / "parsed" / index_name
    parsed_dir.mkdir(parents=True, exist_ok=True)
    for ref, markdown in markdowns.items():
        (parsed_dir / f"{ref}.md").write_text(markdown)

    albert_models = fetch_model_ids()
    backend.create_collection(f"rag-eval-{index_name}", description="RAG retrieval eval corpus")
    documents = {}
    try:
        for ref, markdown in markdowns.items():
            documents[ref] = backend.store_document(ref, markdown)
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
