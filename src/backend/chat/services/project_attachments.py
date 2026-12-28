"""Delete and replace project files."""

from django.conf import settings
from django.db import transaction
from django.utils.module_loading import import_string

import structlog

from core.file_upload.enums import AttachmentStatus

from chat.agent_rag.indexing import is_indexable_for_rag
from chat.enums import AttachmentIndexState
from chat.models import ChatConversationAttachment, ChatProject
from chat.services.storage import bulk_delete_s3_blobs

logger = structlog.get_logger(__name__)


def delete_project_attachment(attachment, replaced_by=None):
    """Delete a project attachment, its companion markdown row, S3 blob, and RAG document.

    Order: RAG document → S3 (original + companion blobs) → companion DB
    row → original DB row. Each step is best-effort: failures are logged
    but never block the user-facing delete, so a brief Albert / S3 hiccup
    can never strand a DB row the user cannot remove. Trade-off accepted:
    orphaned RAG / S3 storage on partial failure.

    Companion handling: non-text uploads carry a hidden `text/markdown`
    attachment row produced at index time (`conversion_from = original.key`,
    distinct S3 key suffixed with `.md`). Both blobs are deleted via
    `bulk_delete_s3_blobs` (set semantics deduplicate any historical rows
    that still share a key with the original); the companion DB row is
    then dropped explicitly so it doesn't outlive the original. Text-only
    uploads have no companion - the bulk filter below is a no-op for them.

    `replaced_by` is the file taking its place, if any: uploads that started to
    replace `attachment` during this cleanup now replace that file instead.
    """
    if attachment.rag_document_id and attachment.project and attachment.project.collection_id:
        try:
            backend_class = import_string(settings.RAG_DOCUMENT_SEARCH_BACKEND)
            backend = backend_class(collection_id=attachment.project.collection_id)
            backend.delete_document(attachment.rag_document_id)
        except Exception:  # pylint: disable=broad-except
            logger.exception(
                "rag_document_delete_failed",
                rag_document_id=attachment.rag_document_id,
                collection_id=attachment.project.collection_id,
            )

    # Companion blobs live at their own S3 keys (since the indexing-time
    # distinct-key change), so collect them up-front and bulk-delete with
    # the original. Set semantics dedup any historical rows that still
    # reuse the original's key.
    companion_qs = ChatConversationAttachment.objects.filter(
        project_id=attachment.project_id,
        conversion_from=attachment.key,
    )
    keys_to_delete = {attachment.key} | set(companion_qs.values_list("key", flat=True))
    bulk_delete_s3_blobs(keys_to_delete)

    try:
        companion_qs.delete()
    except Exception:  # pylint: disable=broad-except
        logger.exception(
            "markdown_companion_delete_failed",
            attachment_id=attachment.pk,
            key=attachment.key,
        )

    with transaction.atomic():
        # The lock waits for an upload being created to replace this file, whose
        # link the deletion would clear
        locked = (
            ChatConversationAttachment.objects.select_for_update()
            .filter(pk__in=[file.pk for file in (attachment, replaced_by) if file])
            .order_by("pk")
            .in_bulk()
        )
        if replaced_by and replaced_by.pk in locked:
            ChatConversationAttachment.objects.filter(
                replaces=attachment, created_at__gt=replaced_by.created_at
            ).update(replaces=replaced_by)
        attachment.delete()


def is_usable(attachment):
    """Whether project members can use `attachment`: safe, and searchable if it can be."""
    if attachment.upload_state != AttachmentStatus.READY:
        return False
    return not is_indexable_for_rag(attachment) or (
        attachment.index_state == AttachmentIndexState.INDEXED
    )


def _superseded_by(attachment):
    """Return the files `attachment` makes obsolete, by id.

    The file it replaces and, when that file was itself waiting to replace
    another or had other replacements waiting, all of those that are older
    than `attachment`.
    """
    files = ChatConversationAttachment.objects.filter(project_id=attachment.project_id)
    superseded = {}
    to_visit = {attachment.replaces_id}
    while to_visit:
        found = files.in_bulk(to_visit)
        superseded.update(found)
        older = files.filter(replaces__in=found, created_at__lt=attachment.created_at)
        to_visit = {file.replaces_id for file in found.values() if file.replaces_id}
        to_visit |= set(older.values_list("pk", flat=True))
        to_visit -= superseded.keys()
    return superseded


def finish_replacement(attachment):
    """Delete the file `attachment` replaces, once `attachment` is usable.

    Called after each indexing attempt. Until then both files are listed, so
    an upload, a malware scan or an indexing that fails leaves the old file in
    place; a successful retry of the indexing finishes the replacement.

    Older replacements that never finished go too. A newer one, still on its
    way, now replaces `attachment`.
    """
    if attachment.replaces_id is None or not is_usable(attachment):
        return
    # One at a time per project: replacements of one file may finish together
    with transaction.atomic():
        ChatProject.objects.select_for_update().filter(pk=attachment.project_id).first()
        try:
            # Another replacement may have changed it during the indexing
            attachment.refresh_from_db(fields=["replaces"])
        except ChatConversationAttachment.DoesNotExist:
            return
        if attachment.replaces_id is None:
            return
        superseded = _superseded_by(attachment)
        # Before the deletion, which clears `replaces`
        ChatConversationAttachment.objects.filter(
            project_id=attachment.project_id,
            replaces__in=superseded,
            created_at__gt=attachment.created_at,
        ).update(replaces=attachment)
    # Out of the transaction: this calls the storage and the RAG backend
    for replaced_id, replaced in superseded.items():
        delete_project_attachment(replaced, replaced_by=attachment)
        logger.info(
            "project_attachment_replaced",
            attachment_id=attachment.pk,
            replaced_id=replaced_id,
            project_id=attachment.project_id,
        )
