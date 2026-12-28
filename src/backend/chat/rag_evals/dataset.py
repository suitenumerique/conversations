"""A RAG eval dataset: a folder of documents and the questions asked about them.

```
<dataset>/
  dataset.json      {"format_version": 1, "name": "<name>"}
  documents/        the documents, any file type production accepts
  questions.jsonl   one question per line
  output/           written by the eval
```

Only `id` and `question` are required. The optional fields each serve one eval, which
scores only the questions that have them: `sources` (the documents the answer needs, each
with its file name in `documents/` as `document` and the `expected_spans` quoted from it),
`expected_answer` and `type`. With one source, `document` and `expected_spans` can be fields
of the question instead. New evals add optional fields, so
`format_version` changes only when a dataset must be rewritten.
"""

import json
from dataclasses import dataclass
from pathlib import Path

FORMAT_VERSION = 1
EXAMPLE = Path(__file__).parent / "example"
_TEXT_FIELDS = ("id", "question", "expected_answer", "type")
_SOURCE_FIELDS = ("document", "expected_spans")
_FIELDS = (*_TEXT_FIELDS, *_SOURCE_FIELDS, "sources")


class DatasetError(ValueError):
    """The dataset folder does not follow the format."""


def is_file_name(name: str) -> bool:
    """Whether `name` is one plain file name, so a path built from it stays in its folder."""
    return name not in {"", ".", ".."} and name == Path(name).name


@dataclass(frozen=True)
class Source:
    """A document the answer needs, by file name, and the spans expected from it."""

    document: str
    expected_spans: tuple[str, ...] | None = None


@dataclass(frozen=True)
class Question:
    """A line of questions.jsonl: `sources` are all the documents its answer needs."""

    id: str
    question: str
    sources: tuple[Source, ...] = ()
    expected_answer: str | None = None
    type: str | None = None


@dataclass(frozen=True)
class Dataset:
    """A loaded dataset. `unknown_fields` are question fields this code does not use."""

    name: str
    path: Path
    questions: list[Question]
    unknown_fields: frozenset[str]

    @property
    def documents_dir(self) -> Path:
        """Where the documents are."""
        return self.path / "documents"

    @property
    def output_dir(self) -> Path:
        """Where the eval writes its index state, parse cache, answers and runs."""
        return self.path / "output"


def document_names(documents_dir: Path) -> list[str]:
    """The document file names, hidden files (such as .DS_Store) left out."""
    return sorted(
        path.name
        for path in documents_dir.iterdir()
        if path.is_file() and not path.name.startswith(".")
    )


def _read_metadata(path: Path) -> dict:
    metadata_path = path / "dataset.json"
    if not metadata_path.is_file():
        raise DatasetError(f"{metadata_path} not found: is {path} a dataset folder?")
    try:
        metadata = json.loads(metadata_path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as error:
        raise DatasetError(f"{metadata_path}: {error}") from error
    if not isinstance(metadata, dict):
        raise DatasetError(f"{metadata_path}: not a JSON object")
    version = metadata.get("format_version")
    if not isinstance(version, int) or version > FORMAT_VERSION:
        raise DatasetError(
            f"{metadata_path}: format_version {version} is not supported "
            f"(this code reads up to {FORMAT_VERSION})"
        )
    name = metadata.get("name") or path.name
    if not isinstance(name, str) or not is_file_name(name):
        raise DatasetError(f"{metadata_path}: name {name} must be a plain file name")
    return metadata | {"name": name}


def _read_source(source: dict, number: int, documents: list[str]) -> Source:
    document, spans = (source.get(key) for key in _SOURCE_FIELDS)
    if spans is not None and not (
        isinstance(spans, list) and all(isinstance(span, str) for span in spans)
    ):
        raise DatasetError(
            f"questions.jsonl line {number}: expected_spans must be a list of strings"
        )
    # The spans are looked up in the parsed document.
    if document is None:
        raise DatasetError(
            f"questions.jsonl line {number}: a source or expected_spans needs a document"
        )
    if document not in documents:
        raise DatasetError(f"questions.jsonl line {number}: {document} is not a file of documents/")
    return Source(document, tuple(spans) if spans else None)


def _read_sources(
    fields: dict, number: int, documents: list[str]
) -> tuple[tuple[Source, ...], set[str]]:
    """The question's sources, in either form, and their unknown fields."""
    short_form = {key: fields[key] for key in _SOURCE_FIELDS if fields.get(key) is not None}
    if short_form.get("expected_spans") == []:
        del short_form["expected_spans"]
    listed = fields.get("sources")
    if listed is None:
        return ((_read_source(short_form, number, documents),) if short_form else ()), set()
    if short_form:
        raise DatasetError(
            f"questions.jsonl line {number}: use sources or document and expected_spans, not both"
        )
    if not (isinstance(listed, list) and listed and all(isinstance(s, dict) for s in listed)):
        raise DatasetError(
            f"questions.jsonl line {number}: sources must be a non-empty list of objects"
        )
    sources, unknown = [], set()
    for item in listed:
        source = _read_source(item, number, documents)
        if source.document in {other.document for other in sources}:
            raise DatasetError(
                f"questions.jsonl line {number}: {source.document} is listed twice in sources"
            )
        sources.append(source)
        unknown |= {f"sources.{key}" for key in item.keys() - set(_SOURCE_FIELDS)}
    return tuple(sources), unknown


def _read_questions(path: Path, documents: list[str]) -> tuple[list[Question], set[str]]:
    questions, unknown, ids = [], set(), set()
    questions_path = path / "questions.jsonl"
    if not questions_path.is_file():
        raise DatasetError(f"{questions_path.name} not found in {path}")
    lines = questions_path.read_text(encoding="utf-8-sig").splitlines()
    for number, line in enumerate(lines, 1):
        if not line.strip():
            continue
        try:
            fields = json.loads(line)
        except json.JSONDecodeError as error:
            raise DatasetError(f"questions.jsonl line {number}: {error}") from error
        if not isinstance(fields, dict):
            raise DatasetError(f"questions.jsonl line {number}: not a JSON object")
        for required in ("id", "question"):
            if not fields.get(required):
                raise DatasetError(f"questions.jsonl line {number}: missing {required}")
        for key in _TEXT_FIELDS:
            if fields.get(key) is not None and not isinstance(fields[key], str):
                raise DatasetError(f"questions.jsonl line {number}: {key} must be a string")
        # The overall row of the metrics.
        if fields.get("type") == "all":
            raise DatasetError(f"questions.jsonl line {number}: type all is reserved")
        if fields["id"] in ids:
            raise DatasetError(f"questions.jsonl line {number}: duplicate id {fields['id']}")
        ids.add(fields["id"])
        sources, unknown_in_sources = _read_sources(fields, number, documents)
        unknown |= (fields.keys() - set(_FIELDS)) | unknown_in_sources
        values = {key: fields.get(key) for key in _TEXT_FIELDS}
        questions.append(Question(**values, sources=sources))
    return questions, unknown


def load_dataset(path: Path) -> Dataset:
    """The dataset in the folder `path`, checked before anything is paid for."""
    metadata = _read_metadata(path)
    documents_dir = path / "documents"
    if not documents_dir.is_dir():
        raise DatasetError(f"{documents_dir} not found")
    documents = document_names(documents_dir)
    if not documents:
        raise DatasetError(f"{documents_dir} has no documents")
    questions, unknown = _read_questions(path, documents)
    return Dataset(
        name=metadata["name"],
        path=path,
        questions=questions,
        unknown_fields=frozenset(unknown),
    )
