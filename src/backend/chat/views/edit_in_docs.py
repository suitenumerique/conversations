"""The "Edit in Docs" action: open an assistant message in a La Suite Docs document.

Conversations calls Docs as an OAuth 2.0 resource server, presenting the user's
stored OIDC access token. The action lives in its own mixin so the main viewset
stays readable.
"""

import re
from urllib.parse import urljoin

from django.conf import settings
from django.utils import formats, timezone
from django.utils.translation import gettext as _

import httpx
import structlog
from rest_framework import decorators, status
from rest_framework.exceptions import ValidationError
from rest_framework.response import Response

from core.analytics import capture_event

from chat import serializers
from chat.docs_client import DocsClient
from chat.views.helpers import conditional_refresh_oidc_token

logger = structlog.get_logger(__name__)


def _build_doc_title():
    """Build a generic timestamped document title, e.g.
    "[L'Assistant] New document 07/22/2026 2:30 p.m.".

    The wording is localised via gettext; the date uses Django's per-locale
    SHORT_DATETIME_FORMAT, so no translation entry is needed for the format.
    """
    formatted_date = formats.date_format(timezone.now(), "SHORT_DATETIME_FORMAT")
    return _("[L'Assistant] New document %(date)s") % {"date": formatted_date}


THEMATIC_BREAK = re.compile(r"^ {0,3}([-*_])(?:[ \t]*\1){2,}[ \t]*$")
SETEXT_UNDERLINE = re.compile(r"^ {0,3}(?:-+|=+)[ \t]*$")
ATX_HEADING = re.compile(r"^ {0,3}#{1,6}(?:[ \t]|$)")
LIST_ITEM = re.compile(r"^ {0,3}(?:[-*+]|\d{1,9}[.)])(?:[ \t]|$)")
# Any indentation or list marker ("- ```"), so fences nested in list items are
# protected too. A backtick fence cannot have a backtick after it, or it is
# inline code ("```x```").
OPENING_FENCE = re.compile(r"^([ \t]*(?:(?:[-*+]|\d{1,9}[.)])[ \t]+)?)(`{3,}(?=[^`]*$)|~{3,})")
CLOSING_FENCE = re.compile(r"^([ \t]*)(`{3,}|~{3,})[ \t]*$")


def _closes_fence(line, fence, max_indent):
    """Whether ``line`` closes a block opened by ``fence``.

    ``max_indent`` is the deepest indentation a closing fence may have.
    """
    match = CLOSING_FENCE.match(line)
    return bool(
        match
        and match.group(2)[0] == fence[0]
        and len(match.group(2)) >= len(fence)
        and len(match.group(1)) <= max_indent
    )


def _merge_consecutive_thematic_breaks(markdown):
    """Collapse thematic breaks separated only by blank lines into the first one.

    Models often repeat separators ("---\\n\\n---"), which Docs renders as two
    dividers. Fenced code is left untouched, and a "---" right under a paragraph
    line is a setext heading underline, not a break. HTML blocks are not
    tracked: a break inside one, after a blank line, can still be merged.
    """
    output, pending_blanks = [], []
    previous_is_break = in_paragraph = in_list = False
    fence, max_close_indent = None, 3

    for line in markdown.split("\n"):
        text = line.removesuffix("\r")  # match CRLF lines, keep them as written
        if fence:
            output.extend(pending_blanks)
            pending_blanks = []
            output.append(line)
            if _closes_fence(text, fence, max_close_indent):
                fence = None
            continue

        if not text.strip():
            pending_blanks.append(line)
            in_paragraph = False
            continue

        is_setext = in_paragraph and bool(SETEXT_UNDERLINE.match(text))
        is_break = bool(THEMATIC_BREAK.match(text)) and not is_setext

        if is_break and previous_is_break:
            pending_blanks = []
            continue

        output.extend(pending_blanks)
        pending_blanks = []
        output.append(line)
        previous_is_break = is_break
        in_paragraph = not (is_break or is_setext or ATX_HEADING.match(text))
        # A list lasts while lines are list items or indented continuations.
        if LIST_ITEM.match(text) and not is_break:
            in_list = True
        elif not text.startswith((" ", "\t")):
            in_list = False
        if fence_match := OPENING_FENCE.match(text):
            fence = fence_match.group(2)
            # Inside a list, a fence closes relative to the item's indentation;
            # elsewhere, at most three spaces (CommonMark).
            max_close_indent = len(fence_match.group(1)) + 3 if in_list else 3
            in_paragraph = False

    output.extend(pending_blanks)
    return "\n".join(output)


def _docs_http_error_response(exc):
    """Map an HTTP error returned by Docs to a meaningful client response.

    Docs rejects the call with a status; flattening all of them to 503 hides
    whether the user must re-authenticate, lacks access, or hit a transient error.
    """
    response = exc.response
    docs_status = response.status_code if response is not None else None

    if docs_status == status.HTTP_401_UNAUTHORIZED:
        # Access token rejected (expired / inactive on introspection). The front
        # can use the code to prompt a fresh login.
        logger.warning("edit_in_docs_token_rejected", status_code=401)
        return Response(
            {
                "detail": "Your Docs session has expired. Please sign in again.",
                "code": "docs_authentication_expired",
            },
            status=status.HTTP_401_UNAUTHORIZED,
        )

    if docs_status == status.HTTP_403_FORBIDDEN:
        # Token valid but the user is not allowed on the Docs side — re-auth won't help.
        logger.warning("edit_in_docs_access_denied", status_code=403)
        return Response(
            {"detail": "You are not allowed to create documents in Docs."},
            status=status.HTTP_403_FORBIDDEN,
        )

    if docs_status is not None and 400 <= docs_status < 500:
        # Docs refused the request itself (e.g. conversion failed, file too big).
        # An integration fault, not user-retryable. Log only the status code for
        # for diagnosis without dumping potentially echoed user content into the logs.
        logger.error("edit_in_docs_request_rejected", status_code=docs_status)
        return Response(
            {"detail": "Could not create the document in Docs."},
            status=status.HTTP_502_BAD_GATEWAY,
        )

    # 5xx (or unknown) — transient Docs error.
    logger.error("edit_in_docs_server_error", status_code=docs_status)
    return Response(
        {"detail": "Docs service is currently unavailable. Please try again later."},
        status=status.HTTP_503_SERVICE_UNAVAILABLE,
    )


class EditInDocsMixin:
    """Adds the ``edit-in-docs`` action to a conversation viewset."""

    @staticmethod
    def _capture_export(request, outcome, docs_status=None):
        """Report the outcome of a Docs export.

        Docs is called from here, so the browser only ever learns "it failed";
        the outcome (and the status Docs answered with) is only knowable here.
        """
        capture_event(
            "conversation_exported_to_docs",
            request.user.pk,
            properties={
                "success": outcome == "success",
                "outcome": outcome,
                "docs_status": docs_status,
            },
        )

    @conditional_refresh_oidc_token
    @decorators.action(
        methods=["post"], detail=True, url_path="edit-in-docs", url_name="edit-in-docs"
    )
    def edit_in_docs(self, request, pk):  # pylint: disable=unused-argument
        """Open a single assistant message in a new Docs document.

        Finds the assistant message by ID within the conversation's message array,
        extracts its markdown text content, and creates a document in Docs so the
        user can keep iterating on it in a real editor.

        Args:
            request: The HTTP request containing message_id in the body.
            pk: The primary key of the chat conversation.

        Returns:
            201 with docId and docUrl on success.
            400 if message_id is missing or the message is not found.
            401/403 if Docs rejects the access token or denies access.
            502 if Docs rejects the request, 503 if Docs is unreachable.
        """
        conversation = self.get_object()

        serializer = serializers.EditInDocsSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        message_id = serializer.validated_data["message_id"]

        # Find the assistant message by ID in the conversation's message array
        message = next(
            (m for m in conversation.messages if m.id == message_id and m.role == "assistant"),
            None,
        )
        if message is None:
            raise ValidationError({"message_id": "Assistant message not found."})

        # Content is already markdown — just join the text parts. Older/hydrated
        # messages may carry their text in the deprecated `content` field with no
        # populated text parts, so fall back to it (mirrors the frontend gate).
        content = "\n\n".join(part.text for part in message.parts if part.type == "text")
        if not content:
            content = message.content

        if not content:
            raise ValidationError({"message_id": "Message has no text content."})

        title = _build_doc_title()

        docs_client = DocsClient()
        try:
            doc_data = docs_client.create_document(
                title=title,
                content=_merge_consecutive_thematic_breaks(content),
                session=request.session,  # for OIDC token
            )
        except httpx.HTTPStatusError as exc:
            # Docs answered with a 4xx/5xx — map it to a meaningful client status
            # instead of masking everything as 503.
            docs_status = exc.response.status_code if exc.response is not None else None
            self._capture_export(request, "docs_http_error", docs_status=docs_status)
            return _docs_http_error_response(exc)
        except httpx.RequestError as exc:
            # Transport failure (connection refused, timeout, DNS) — Docs unreachable.
            logger.exception("edit_in_docs_unreachable", error_type=type(exc).__name__)
            self._capture_export(request, "docs_unreachable")
            return Response(
                {"detail": "Docs service is currently unavailable. Please try again later."},
                status=status.HTTP_503_SERVICE_UNAVAILABLE,
            )

        self._capture_export(request, "success")

        return Response(
            {
                "docId": doc_data["id"],
                "docUrl": urljoin(settings.DOCS_BASE_URL, f"docs/{doc_data['id']}/"),
            },
            status=status.HTTP_201_CREATED,
        )
