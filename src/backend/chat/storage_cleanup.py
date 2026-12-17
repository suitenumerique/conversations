"""Deletion of the files stored under a conversation or a project."""

from django.core.files.storage import default_storage

import structlog
from botocore.exceptions import BotoCoreError, ClientError

from core.log_fields import safe_error_fields

logger = structlog.get_logger(__name__)


def _walk(folder):
    """Yield the key of every file under ``folder``, sub-folders included."""
    dirs, names = default_storage.listdir(folder)
    for name in names:
        yield f"{folder}/{name}"
    for directory in dirs:
        yield from _walk(f"{folder}/{directory}")


def delete_holder_files(holder_id) -> int:
    """Delete every file stored under a conversation's or a project's folder.

    Every key written for a holder starts with its id: attachments and their
    Markdown companions under ``attachments/``, generated decks (which have no
    row) under ``generated/``. Best-effort: failures are logged, never raised.
    Returns how many files were deleted.
    """
    folder = str(holder_id)
    try:
        keys = list(_walk(folder))
    except FileNotFoundError:
        return 0  # A file system storage, where nothing was ever stored there.
    except (BotoCoreError, ClientError, OSError) as exc:
        logger.error("holder_files_listing_failed", folder=folder, **safe_error_fields(exc))
        return 0
    deleted = 0
    for key in keys:
        try:
            default_storage.delete(key)
        except BotoCoreError, ClientError, OSError:
            logger.exception("s3_object_delete_failed", key=key)
        else:
            deleted += 1
    return deleted
