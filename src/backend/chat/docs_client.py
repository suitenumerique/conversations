"""Implementation of the La Suite Docs External API."""

import dataclasses
import re
import uuid
from datetime import datetime
from enum import StrEnum
from io import BytesIO
from urllib.parse import urljoin, urlparse

from django.conf import settings
from django.core.exceptions import PermissionDenied
from django.utils.dateparse import parse_datetime

import httpx
import structlog
from asgiref.sync import sync_to_async

from core import instrumentation
from core.log_fields import safe_error_fields

logger = structlog.get_logger(__name__)

# Candidate URLs in free text; trailing punctuation is stripped afterwards.
# Brackets, parentheses and commas end a candidate so that markdown links like
# [url](url) and comma-separated links split into separate URLs.
_URL_CANDIDATE_RE = re.compile(r"https?://[^\s<>\"'`\[\](),]+", re.IGNORECASE)
_URL_TRAILING_PUNCTUATION = ".,;:!?)]}*_"

# Wait applied when Docs throttles without a usable Retry-After header.
DEFAULT_RETRY_AFTER_SECONDS = 60


class DocsFetchFailure(StrEnum):
    """Coarse reason a Docs document could not be read."""

    UNAUTHENTICATED = "unauthenticated"
    FORBIDDEN = "forbidden"
    NOT_FOUND = "not_found"
    UNAVAILABLE = "unavailable"
    TOO_LARGE = "too_large"
    EMPTY = "empty"
    STORAGE_FAILED = "storage_failed"
    OVER_LIMIT = "over_limit"
    RATE_LIMITED = "rate_limited"


class DocsFetchError(Exception):
    """Raised when a Docs document cannot be read, carrying the coarse reason.

    ``retry_after`` is the wait in seconds Docs asked for, set on RATE_LIMITED only.
    """

    def __init__(self, reason: DocsFetchFailure, retry_after: int | None = None):
        super().__init__(reason)
        self.reason = reason
        self.retry_after = retry_after


@dataclasses.dataclass(frozen=True)
class DocsDocument:
    """Markdown content of a Docs document."""

    title: str
    content: str


@dataclasses.dataclass(frozen=True)
class DocsChild:
    """A direct child of a Docs document, as listed by Docs."""

    id: uuid.UUID
    title: str
    numchild: int
    depth: int
    excerpt: str
    updated_at: datetime | None


@dataclasses.dataclass(frozen=True)
class DocsChildrenPage:
    """One page of the children of a Docs document."""

    count: int
    next_page: int | None
    results: list[DocsChild]


def _parse_child(data: dict) -> DocsChild:
    """Build a DocsChild from one listed row, reading only the fields used."""
    updated_at = data.get("updated_at")
    return DocsChild(
        id=uuid.UUID(data["id"]),
        title=str(data.get("title") or ""),
        numchild=int(data.get("numchild") or 0),
        depth=int(data["depth"]),
        excerpt=str(data.get("excerpt") or ""),
        updated_at=parse_datetime(updated_at) if updated_at else None,
    )


def _retry_after_seconds(response: httpx.Response) -> int:
    """Return the Retry-After of a throttled response, in whole seconds."""
    try:
        return max(0, int(response.headers["Retry-After"]))
    except KeyError, ValueError:
        return DEFAULT_RETRY_AFTER_SECONDS


def safe_file_stem(title: str) -> str:
    """Strip path separators and control characters so the title is a safe filename."""
    return re.sub(r"[/\\\x00-\x1f]", " ", title or "").strip() or "document"


def docs_document_url(document_id: uuid.UUID) -> str:
    """Return the browser URL of a Docs document."""
    return urljoin(settings.DOCS_BASE_URL, f"docs/{document_id}/")


def _parse_canonical_uuid(value: str) -> uuid.UUID | None:
    """Parse a UUID only in its canonical hyphenated form."""
    try:
        parsed = uuid.UUID(value)
    except ValueError:
        return None
    return parsed if str(parsed) == value.lower() else None


def _url_origin(parsed_url) -> tuple[str, str | None, int | None] | None:
    """Return the (scheme, host, port) of a parsed URL, or None if its port is invalid."""
    try:
        port = parsed_url.port
    except ValueError:
        return None
    return parsed_url.scheme.lower(), parsed_url.hostname, port


def extract_docs_document_ids(text: str) -> list[uuid.UUID]:
    """Return the ids of the Docs documents linked in ``text``, deduplicated, in order.

    A Docs link has the scheme and host of ``DOCS_BASE_URL`` and a ``docs/<uuid>/``
    path under it. Query strings and fragments are ignored.
    """
    docs_base_url = urlparse(urljoin(settings.DOCS_BASE_URL, "docs/"))
    docs_origin = _url_origin(docs_base_url)
    document_path_re = re.compile(
        rf"^{re.escape(docs_base_url.path)}(?P<document_id>[^/]+)/?$", re.IGNORECASE
    )

    document_ids: list[uuid.UUID] = []
    for candidate in _URL_CANDIDATE_RE.findall(text):
        try:
            parsed_url = urlparse(candidate.rstrip(_URL_TRAILING_PUNCTUATION))
        except ValueError:
            continue
        if _url_origin(parsed_url) != docs_origin:
            continue
        if not (match := document_path_re.match(parsed_url.path)):
            continue
        document_id = _parse_canonical_uuid(match.group("document_id"))
        if document_id is not None and document_id not in document_ids:
            document_ids.append(document_id)
    return document_ids


def _fetch_failure_from_status(docs_status: int) -> DocsFetchFailure:
    """Map the HTTP status returned by Docs to a coarse failure reason."""
    # Docs answers 400 when the token belongs to an ended identity provider session.
    if docs_status in (httpx.codes.UNAUTHORIZED, httpx.codes.BAD_REQUEST):
        logger.warning("docs_fetch_unauthenticated", status_code=docs_status)
        return DocsFetchFailure.UNAUTHENTICATED
    if docs_status == httpx.codes.FORBIDDEN:
        # Also returned for every action missing from Docs' EXTERNAL_API setting.
        logger.warning(
            "docs_fetch_forbidden",
            status_code=docs_status,
            hint="allow 'formatted_content' in Docs' EXTERNAL_API documents actions",
        )
        return DocsFetchFailure.FORBIDDEN
    if docs_status == httpx.codes.NOT_FOUND:
        return DocsFetchFailure.NOT_FOUND
    logger.error("docs_fetch_failed", status_code=docs_status)
    return DocsFetchFailure.UNAVAILABLE


class DocsClient:
    """
    Client for interacting with the La Suite Docs External API.
    It provides methods to:
        - Create a new document in Docs
        - Read a document as markdown
        - ... more methods can be added here as needed.
    """

    def __init__(self):
        """Initialize the DocsClient with necessary configuration.
        The API URL and timeout are set based on Django settings."""
        self.timeout = settings.DOCS_API_TIMEOUT
        self.api_url = urljoin(settings.DOCS_BASE_URL, "external_api/v1.0/")

    def get_access_token(self, session):
        """Retrieve the OIDC access token from the user's session."""
        access_token = session.get("oidc_access_token")
        if not access_token:
            raise PermissionDenied("User is not authenticated with OIDC.")
        return access_token

    def create_document(self, title: str, content: str, session) -> dict:
        """
        POST /external_api/v1.0/documents/ with markdown file upload (multipart).
        """
        access_token = self.get_access_token(session)
        file = BytesIO(content.encode("utf-8"))
        file.name = f"{safe_file_stem(title)}.md"
        with instrumentation.outgoing_request("docs", "create_document") as observed:
            response = httpx.post(
                urljoin(self.api_url, "documents/"),
                headers={"Authorization": f"Bearer {access_token}"},
                files={"file": (file.name, file, "text/markdown")},
                timeout=self.timeout,
            )
            observed.status = response.status_code
            response.raise_for_status()
        return response.json()

    async def _get_json(self, path: str, params: dict, session, operation: str):
        """GET ``path`` on the Docs API as the user and return the decoded JSON.

        Raises:
            PermissionDenied: the session holds no OIDC access token.
            DocsFetchError: Docs refused the request, throttled it, could not be
                reached or did not answer JSON.
        """
        # The session may be lazily loaded from the database.
        access_token = await sync_to_async(self.get_access_token)(session)
        try:
            with instrumentation.outgoing_request("docs", operation) as observed:
                async with httpx.AsyncClient(timeout=self.timeout) as client:
                    response = await client.get(
                        urljoin(self.api_url, path),
                        params=params,
                        headers={"Authorization": f"Bearer {access_token}"},
                    )
                observed.status = response.status_code
                response.raise_for_status()
        except httpx.HTTPStatusError as exc:
            if exc.response.status_code == httpx.codes.TOO_MANY_REQUESTS:
                logger.warning("docs_fetch_rate_limited", operation=operation)
                raise DocsFetchError(
                    DocsFetchFailure.RATE_LIMITED, retry_after=_retry_after_seconds(exc.response)
                ) from exc
            raise DocsFetchError(_fetch_failure_from_status(exc.response.status_code)) from exc
        except httpx.RequestError as exc:
            logger.warning("docs_fetch_unreachable", **safe_error_fields(exc))
            raise DocsFetchError(DocsFetchFailure.UNAVAILABLE) from exc

        # A proxy in front of Docs may answer 200 with a login page instead of JSON.
        try:
            return response.json()
        except ValueError as exc:
            # No traceback: the error text can quote the response, i.e. document content.
            logger.error("docs_fetch_unexpected_response", **safe_error_fields(exc))
            raise DocsFetchError(DocsFetchFailure.UNAVAILABLE) from None

    async def fetch_document_markdown(self, document_id: uuid.UUID, session) -> DocsDocument:
        """
        GET /external_api/v1.0/documents/{id}/formatted-content/?content_format=markdown.

        Raises:
            PermissionDenied: the session holds no OIDC access token.
            DocsFetchError: Docs refused the request or could not be reached.
        """
        data = await self._get_json(
            f"documents/{document_id}/formatted-content/",
            {"content_format": "markdown"},
            session,
            "fetch_document",
        )
        try:
            title = data.get("title") or ""
            content = data.get("content") or ""
            if not isinstance(title, str) or not isinstance(content, str):
                raise TypeError("Docs document title and content must be strings")
            return DocsDocument(title=title, content=content)
        except (TypeError, AttributeError) as exc:
            # No traceback: the error text can quote the response, i.e. document content.
            logger.error("docs_fetch_unexpected_response", **safe_error_fields(exc))
            raise DocsFetchError(DocsFetchFailure.UNAVAILABLE) from None

    async def list_children(
        self, document_id: uuid.UUID, session, *, page: int = 1, page_size: int = 50
    ) -> DocsChildrenPage:
        """
        GET /external_api/v1.0/documents/{id}/children/?page=&page_size=.

        Docs lists the direct children in ``path`` order. ``session`` is anything
        holding ``oidc_access_token``: a request session or a session store.

        Raises:
            PermissionDenied: the session holds no OIDC access token.
            DocsFetchError: Docs refused the request or could not be reached.
        """
        data = await self._get_json(
            f"documents/{document_id}/children/",
            {"page": page, "page_size": page_size},
            session,
            "list_children",
        )
        try:
            return DocsChildrenPage(
                count=int(data["count"]),
                next_page=page + 1 if data.get("next") else None,
                results=[_parse_child(row) for row in data["results"]],
            )
        except (KeyError, TypeError, ValueError, AttributeError) as exc:
            # No traceback: the error text can quote the response, i.e. document titles.
            logger.error("docs_fetch_unexpected_response", **safe_error_fields(exc))
            raise DocsFetchError(DocsFetchFailure.UNAVAILABLE) from None
