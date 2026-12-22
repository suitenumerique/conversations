"""A RAG eval dataset: a folder of documents and the questions asked about them.

```
<dataset>/
  dataset.json      {"format_version": 1, "name": "<name>"}
  documents/        the documents, any file type production accepts
  questions.jsonl   one question per line
  output/           written by the eval
```

Only `id` and `question` are required. The optional fields each serve one eval, which
scores only the questions that have them: `document` (the gold file name in
`documents/`), `expected_answer`, `expected_spans` (quoted from the gold document)
and `type`. New evals add optional fields, so
`format_version` changes only when a dataset must be rewritten.
"""

import json
from dataclasses import dataclass
from pathlib import Path

FORMAT_VERSION = 1
EXAMPLE = Path(__file__).parent / "example"
_TEXT_FIELDS = ("id", "question", "document", "expected_answer", "type")
_FIELDS = (*_TEXT_FIELDS, "expected_spans")


class DatasetError(ValueError):
    """The dataset folder does not follow the format."""


def is_file_name(name: str) -> bool:
    """Whether `name` is one plain file name, so a path built from it stays in its folder."""
    return name not in {"", ".", ".."} and name == Path(name).name


@dataclass(frozen=True)
class Question:
    """A line of questions.jsonl: `document` is the file name of its gold document."""

    id: str
    question: str
    document: str | None = None
    expected_answer: str | None = None
    expected_spans: tuple[str, ...] | None = None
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


def _check_document(fields: dict, number: int, documents: list[str]) -> None:
    document = fields.get("document")
    if document is not None and document not in documents:
        raise DatasetError(f"questions.jsonl line {number}: {document} is not a file of documents/")
    # It is looked up in the parsed gold document.
    if fields.get("expected_spans") and document is None:
        raise DatasetError(f"questions.jsonl line {number}: expected_spans needs a document")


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
        spans = fields.get("expected_spans")
        if spans is not None and not (
            isinstance(spans, list) and all(isinstance(span, str) for span in spans)
        ):
            raise DatasetError(
                f"questions.jsonl line {number}: expected_spans must be a list of strings"
            )
        # The overall row of the metrics.
        if fields.get("type") == "all":
            raise DatasetError(f"questions.jsonl line {number}: type all is reserved")
        if fields["id"] in ids:
            raise DatasetError(f"questions.jsonl line {number}: duplicate id {fields['id']}")
        ids.add(fields["id"])
        _check_document(fields, number, documents)
        unknown |= fields.keys() - set(_FIELDS)
        values = {key: fields.get(key) for key in _TEXT_FIELDS}
        questions.append(Question(**values, expected_spans=tuple(spans) if spans else None))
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
