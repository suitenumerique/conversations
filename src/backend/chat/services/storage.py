"""Object storage cleanup."""

from django.core.files.storage import default_storage

import structlog
from botocore.exceptions import BotoCoreError, ClientError

logger = structlog.get_logger(__name__)


def bulk_delete_s3_blobs(keys):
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
