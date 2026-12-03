"""Storage objects the presentation tools and their Celery tasks read and write."""

from uuid import uuid4

from django.conf import settings
from django.core.files.base import ContentFile
from django.core.files.storage import default_storage

import structlog

from core.log_fields import safe_error_fields

from chat.agent_rag.document_converter.guards import DocumentTooLargeError, guard_zip_bomb
from chat.constants import PRESENTATION_EXCHANGE_PREFIX

logger = structlog.get_logger(__name__)


class UserTemplateDeletedError(Exception):
    """The user template is no longer in storage."""


class UserTemplateTooLargeError(Exception):
    """The user template is over the upload limit, or would expand too much."""


def read_user_template(key: str) -> bytes:
    """
    Read a user template from storage, refusing a deleted or oversized file and a
    decompression bomb.

    The size is the stored one: a presigned upload is not held to the limit.
    """
    if not default_storage.exists(key):
        raise UserTemplateDeletedError
    if default_storage.size(key) > settings.ATTACHMENT_MAX_SIZE:
        raise UserTemplateTooLargeError
    with default_storage.open(key) as file:
        blob = file.read()
    try:
        guard_zip_bomb(blob)
    except DocumentTooLargeError as exc:
        raise UserTemplateTooLargeError from exc
    return blob


def write_exchange(content: bytes) -> str:
    """
    Store content passed between a tool and its task, and return its key.

    It holds user content, so it never goes through Redis: Celery logs the
    arguments of a task the worker does not know, as during a rolling deploy.
    """
    return default_storage.save(
        f"{PRESENTATION_EXCHANGE_PREFIX}{uuid4()}.json", ContentFile(content)
    )


def read_exchange(key: str) -> bytes:
    """Read content passed between a tool and its task."""
    with default_storage.open(key, "rb") as file:
        return file.read()


def delete_exchange(key: str) -> None:
    """Delete content that was exchanged. Never raises: the periodic purge catches up."""
    try:
        default_storage.delete(key)
    except Exception as exc:  # noqa: BLE001  # pylint: disable=broad-exception-caught
        logger.warning("presentation_exchange_delete_failed", **safe_error_fields(exc))
