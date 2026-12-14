"""Index a dataset's documents once into a persistent Albert collection."""

import hashlib
import mimetypes
import shutil
import time
from collections.abc import Callable
from datetime import UTC, datetime
from functools import partial
from pathlib import Path

from django.conf import settings

import httpx
import structlog
from pydantic import BaseModel

from chat.agent_rag.document_rag_backends.albert_rag_backend import AlbertRagBackend
from chat.agent_rag.indexing import _is_transient_rag_error
from chat.rag_evals.dataset import Dataset, document_names, is_file_name
from chat.rag_evals.search import fetch_collection_size, fetch_model_ids

logger = structlog.get_logger(__name__)


class IndexState(BaseModel):
    """What was indexed where: the Albert document id of each document, by file name, and
    the SHA-256 of the file it was indexed from."""

    index_name: str
    collection_id: str
    documents: dict[str, str]
    digests: dict[str, str]
    parser: str
    indexed_at: datetime
    albert_models: list[str]


def _state_path(dataset: Dataset, index_name: str, suffix: str = ".json") -> Path:
    """The state of the index, or with the suffix `.json.partial`, of its unfinished
    indexing. No index name gives a finished state that ends that way."""
    # The parse cache, which is deleted on a parser change, is a folder of this name too.
    if not is_file_name(index_name):
        raise ValueError(f"Index name {index_name} must be a plain file name")
    return dataset.output_dir / "state" / f"{index_name}{suffix}"


def _save(state: IndexState, path: Path) -> None:
    """Write the state whole, so Ctrl-C cannot leave a truncated file."""
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(".tmp")
    temporary.write_text(state.model_dump_json(indent=2), encoding="utf-8")
    temporary.replace(path)


def _retry[T](call: Callable[[], T], event: str, name: str) -> T:
    """Run an Albert call, retrying transient errors as production does."""
    attempts = settings.RAG_STORE_MAX_ATTEMPTS
    for attempt in range(1, attempts + 1):
        try:
            return call()
        except httpx.HTTPError as error:
            if attempt == attempts or not _is_transient_rag_error(error):
                logger.error(f"{event}_failed", document=name)
                raise
            logger.warning(f"{event}_retrying", document=name, attempt=attempt)
            time.sleep(settings.RAG_STORE_RETRY_DELAY_SECONDS)
    raise AssertionError("unreachable: the loop returns or raises")


def document_digests(documents_dir: Path) -> dict[str, str]:
    """The SHA-256 of each document, by file name."""
    return {
        name: hashlib.sha256((documents_dir / name).read_bytes()).hexdigest()
        for name in document_names(documents_dir)
    }


def parse_documents(
    backend: AlbertRagBackend, documents_dir: Path, parsed_dir: Path
) -> dict[str, tuple[str, str]]:
    """Each document parsed with the production parser, as Markdown and the SHA-256 of the
    bytes it was parsed from, by file name.

    The content type comes from the file extension, as for an upload. A document already
    parsed into `parsed_dir` is not parsed again while the digest saved with it shows the
    document is unchanged, as OCR is slow and paid.
    """
    parsed = {}
    for name in document_names(documents_dir):
        content = (documents_dir / name).read_bytes()
        digest = hashlib.sha256(content).hexdigest()
        path = parsed_dir / f"{name}.md"
        digest_path = parsed_dir / f"{name}.sha256"
        cached = (
            path.exists()
            and digest_path.exists()
            and digest_path.read_text(encoding="utf-8") == digest
        )
        if not cached:
            content_type = mimetypes.guess_type(name)[0] or "application/octet-stream"
            markdown = _retry(
                partial(backend.parse_document, name, content_type, content),
                "rag_eval_parse",
                name,
            )
            path.write_text(markdown, encoding="utf-8")
        digest_path.write_text(digest, encoding="utf-8")
        parsed[name] = (path.read_text(encoding="utf-8"), digest)
    return parsed


def index_dataset(dataset: Dataset, index_name: str) -> IndexState:
    """Store each document's Markdown under its file name in a new collection.

    Documents are all parsed first, so a document that cannot be parsed leaves nothing
    in Albert. The stored ones are saved to a partial state as they go, so indexing again
    after a failure resumes in the same collection. The Markdown is kept in
    `output/parsed/<index>/` to inspect parsing issues, and reused by the next indexing
    under the same name and parser.
    """
    parser = settings.RAG_DOCUMENT_PARSER
    state_path = _state_path(dataset, index_name)
    if state_path.exists():
        raise FileExistsError(
            f"{state_path} already exists: delete it, or pick another --index-name"
        )
    partial_path = _state_path(dataset, index_name, ".json.partial")
    previous = (
        IndexState.model_validate_json(partial_path.read_text(encoding="utf-8"))
        if partial_path.exists()
        else None
    )
    if previous and previous.parser != parser:
        raise ValueError(
            f"{partial_path} was indexed with {previous.parser}, not {parser}: delete it"
        )

    backend = AlbertRagBackend()
    parsed_dir = dataset.output_dir / "parsed" / index_name
    parser_file = parsed_dir / ".parser"
    if parsed_dir.exists() and (
        not parser_file.exists() or parser_file.read_text(encoding="utf-8") != parser
    ):
        shutil.rmtree(parsed_dir)
    parsed_dir.mkdir(parents=True, exist_ok=True)
    parser_file.write_text(parser, encoding="utf-8")
    parsed = parse_documents(backend, dataset.documents_dir, parsed_dir)
    for name, digest in (previous.digests if previous else {}).items():
        if name not in parsed or parsed[name][1] != digest:
            raise ValueError(
                f"{name} changed since the failed indexing, which stored it: delete "
                f"{partial_path} or pick another --index-name"
            )

    albert_models = fetch_model_ids()
    if previous:
        backend.collection_id = previous.collection_id
    else:
        backend.create_collection(f"rag-eval-{index_name}", description="RAG eval dataset")
    state = IndexState(
        index_name=index_name,
        collection_id=backend.collection_id,
        documents=previous.documents if previous else {},
        digests=previous.digests if previous else {},
        parser=parser,
        indexed_at=datetime.now(UTC),
        albert_models=albert_models,
    )
    _save(state, partial_path)
    for name, (markdown, digest) in parsed.items():
        if name in state.documents:
            continue
        state.documents[name] = _retry(
            partial(backend.store_document, name, markdown), "rag_eval_store", name
        )
        state.digests[name] = digest
        _save(state, partial_path)
        logger.info("rag_eval_document_indexed", document=name, chars=len(markdown))

    # A retried upload that Albert had stored would add the document twice.
    size = fetch_collection_size(state.collection_id)
    if size != len(state.documents):
        raise ValueError(
            f"Albert collection {state.collection_id} holds {size} documents, not "
            f"{len(state.documents)}: an upload was stored twice. Index again under "
            "another --index-name"
        )
    state.indexed_at = datetime.now(UTC)
    _save(state, state_path)
    partial_path.unlink(missing_ok=True)
    return state


def load_state(dataset: Dataset, index_name: str) -> IndexState:
    """The state written by `index_dataset`."""
    path = _state_path(dataset, index_name)
    return IndexState.model_validate_json(path.read_text(encoding="utf-8"))
