"""Deletion of the files stored under a conversation or a project."""

from django.core.files.storage import default_storage

import structlog
from botocore.exceptions import BotoCoreError, ClientError

from core.log_fields import safe_error_fields

from conversations.celery_app import app

logger = structlog.get_logger(__name__)


class StorageCleanupError(Exception):
    """Some files of a holder could not be listed or deleted; the errors are logged."""

    def __init__(self, deleted: int):
        super().__init__(f"{deleted} files deleted before the failure")
        self.deleted = deleted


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
    row) under ``generated/``. Every key is tried, then StorageCleanupError is
    raised if any failed: running again only finds the files still there.
    Returns how many files were deleted.
    """
    folder = str(holder_id)
    try:
        keys = list(_walk(folder))
    except FileNotFoundError:
        return 0  # A file system storage, where nothing was ever stored there.
    except (BotoCoreError, ClientError, OSError) as exc:
        logger.error("holder_files_listing_failed", folder=folder, **safe_error_fields(exc))
        raise StorageCleanupError(0) from exc
    deleted = 0
    failed = False
    for key in keys:
        try:
            default_storage.delete(key)
        except (BotoCoreError, ClientError, OSError) as exc:
            logger.error("s3_object_delete_failed", key=key, **safe_error_fields(exc))
            failed = True
        else:
            deleted += 1
    if failed:
        raise StorageCleanupError(deleted)
    return deleted


@app.task(
    ignore_result=True,
    autoretry_for=(StorageCleanupError,),
    retry_backoff=True,
    max_retries=3,
)
def delete_holder_files_task(holder_id: str) -> None:
    """Delete the files of a deleted conversation or project (see chat.signals).

    Retried on storage errors: once the delete is committed, nothing else
    would delete these files but the manual delete_orphan_files command.
    """
    deleted = delete_holder_files(holder_id)
    logger.info("holder_files_deleted", holder_id=holder_id, deleted=deleted)
