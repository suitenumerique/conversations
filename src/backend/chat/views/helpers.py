"""Shared helpers for the chat views."""

from django.conf import settings
from django.core.files.storage import default_storage
from django.utils.decorators import method_decorator

import structlog
from botocore.exceptions import BotoCoreError, ClientError
from lasuite.oidc_login.decorators import refresh_oidc_access_token

from core.file_upload.mixins import AttachmentMixin
from core.log_fields import safe_error_fields

logger = structlog.get_logger(__name__)


def conditional_refresh_oidc_token(func):
    """
    Conditionally apply refresh_oidc_access_token decorator.

    The decorator is only applied if OIDC_STORE_REFRESH_TOKEN is True, meaning
    we can actually refresh something. Broader settings checks are done in settings.py.
    """
    if settings.OIDC_STORE_REFRESH_TOKEN:
        return method_decorator(refresh_oidc_access_token)(func)

    return func


def _bulk_delete_s3_blobs(keys):
    """Best-effort S3 cleanup for a set of keys.

    Used on conversation/project bulk delete paths where Django CASCADE drops
    attachment rows but never touches object storage. Each failure is logged;
    none re-raised. Markdown companions have their own `.md` key, but the
    caller passes a deduplicated iterable since historical companions may
    still share their key with the original.
    """
    for key in keys:
        if not key:
            continue
        try:
            default_storage.delete(key)
        except BotoCoreError, ClientError, OSError:
            logger.exception("s3_object_delete_failed", key=key)


def _delete_generated_files(conversation_ids):
    """Best-effort S3 cleanup of the files generated in these conversations.

    Generated decks have no attachment row, so the attachment-key cleanup
    misses them: list each conversation's ``generated/`` folder instead.
    Failures are logged, never re-raised.
    """
    for conversation_id in conversation_ids:
        folder = f"{conversation_id}/{AttachmentMixin.GENERATED_FOLDER}"
        try:
            _dirs, names = default_storage.listdir(folder)
        except FileNotFoundError:
            continue  # A file system storage, where nothing was ever generated.
        except (BotoCoreError, ClientError, OSError) as exc:
            logger.error("generated_files_listing_failed", folder=folder, **safe_error_fields(exc))
            continue
        _bulk_delete_s3_blobs(f"{folder}/{name}" for name in names)
