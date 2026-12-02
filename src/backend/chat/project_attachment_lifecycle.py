"""Delete project attachment rows and clean up their storage."""

from django.conf import settings
from django.db import transaction
from django.utils.module_loading import import_string

import structlog

from chat.models import ChatConversationAttachment

logger = structlog.get_logger("chat.views.attachments")


def delete_project_attachment(attachment):
    """Remove an attachment and its companions, retaining storage until commit."""
    from chat.views.helpers import _bulk_delete_s3_blobs  # pylint: disable=import-outside-toplevel

    collection_id = attachment.project.collection_id
    rag_document_id = attachment.rag_document_id
    companions = ChatConversationAttachment.objects.filter(
        project_id=attachment.project_id, conversion_from=attachment.key
    )
    keys = {attachment.key} | set(companions.values_list("key", flat=True))

    def clean_storage():
        if rag_document_id and collection_id:
            try:
                backend = import_string(settings.RAG_DOCUMENT_SEARCH_BACKEND)(
                    collection_id=collection_id
                )
                backend.delete_document(rag_document_id)
            except Exception:  # pylint: disable=broad-except
                logger.exception(
                    "rag_document_delete_failed",
                    rag_document_id=rag_document_id,
                    collection_id=collection_id,
                )
        _bulk_delete_s3_blobs(keys)

    transaction.on_commit(clean_storage, robust=True)
    companions.delete()
    attachment.delete()
