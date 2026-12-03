"""Storage objects the presentation tools and their Celery tasks read and write."""

import secrets
from uuid import uuid4

from django.conf import settings
from django.core.files.base import ContentFile
from django.core.files.storage import default_storage

import structlog
from pydantic import BaseModel

from core.log_fields import safe_error_fields

from chat.constants import PRESENTATION_EXCHANGE_PREFIX
from chat.file_generation import Presentation, PresentationStyle, TemplatedPresentation

logger = structlog.get_logger(__name__)

PPTX_EXTENSION = "pptx"

# Generated decks are ephemeral, one-off artifacts with no attachment row to back
# them, so they live under a dedicated prefix rather than the durable
# ``attachments/`` folder. This lets a storage lifecycle rule expire objects under
# ``<conversation>/generated/`` without ever touching real attachments; configure
# such a rule on the bucket, as nothing else prunes these objects.
GENERATED_FOLDER = "generated"


class DeckContent(BaseModel):
    """What a deck is built from, as handed to its task."""

    presentation: Presentation | TemplatedPresentation
    style: PresentationStyle


class UserTemplateDeletedError(Exception):
    """The user template is no longer in storage."""


class UserTemplateTooLargeError(Exception):
    """The user template is over the upload limit."""


def read_user_template(key: str) -> bytes:
    """
    Read a user template from storage, refusing a deleted or oversized file.

    The size is the stored one: a presigned upload is not held to the limit.
    """
    if not default_storage.exists(key):
        raise UserTemplateDeletedError
    if default_storage.size(key) > settings.ATTACHMENT_MAX_SIZE:
        raise UserTemplateTooLargeError
    with default_storage.open(key) as file:
        return file.read()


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


def build_object_name() -> str:
    """
    Build a non-guessable file name, shaped as ``presentation_<hex>.pptx``.

    The name stays fixed rather than drawn from the deck title: the title is
    written by the deck agent, which read the documents, and the presigned URL
    that carries the name goes back to the main model.
    """
    return f"presentation_{secrets.token_hex(4)}.{PPTX_EXTENSION}"


def store_deck(conversation_id: str, blob: bytes) -> str:
    """
    Write a deck to object storage and return its key.

    The deck is a one-off artifact, so no attachment row is created: it is
    reachable through a signed, time-limited URL rather than a durable record.
    The key is scoped to the conversation to keep the artifact tied to it, under
    the ``generated`` prefix so a lifecycle rule can prune it (see GENERATED_FOLDER).
    """
    # The last segment is not a UUID, so this key does NOT match
    # AttachmentMixin.MEDIA_STORAGE_URL_PATTERN and cannot be served through the
    # cookie-authenticated media proxy: the deck is reached only via the
    # presigned URL the tool signs. Route it through the proxy and it would 403.
    #
    # Storage may hand back a different name than requested (S3 is configured
    # with AWS_S3_FILE_OVERWRITE=False), so return the key that was written.
    return default_storage.save(
        f"{conversation_id}/{GENERATED_FOLDER}/{build_object_name()}", ContentFile(blob)
    )
