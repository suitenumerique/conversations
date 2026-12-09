"""Index a Docs snapshot into its conversation's RAG collection, from a worker.

The chat turn indexes the snapshots of pasted links through
`index_conversation_document_task` and blocks on its result. The sub-pages import
already runs in a Celery task, which must not block on another task, so it
parses and stores here, in-process, with the same parser, backend and retries.
"""

import asyncio

from django.conf import settings
from django.core.files.storage import default_storage
from django.utils import timezone
from django.utils.module_loading import import_string

import structlog
from asgiref.sync import sync_to_async

from chat.agent_rag.indexing import parse_and_store_with_retry
from chat.enums import CollectionIndexState
from chat.models import ChatConversation, ChatConversationAttachment

# Keep at the top of the file to avoid mocking issues
document_store_backend = import_string(settings.RAG_DOCUMENT_SEARCH_BACKEND)

logger = structlog.get_logger(__name__)

# The next turn re-indexes these conversations, snapshots included.
_REINDEXED_BY_NEXT_TURN = frozenset(
    {CollectionIndexState.DEINDEXED, CollectionIndexState.ERROR, CollectionIndexState.INDEXING}
)


class SnapshotIndexingError(Exception):
    """The RAG backend stored the snapshot without returning its document id."""


def _bind_collection(conversation: ChatConversation):
    """Return a backend bound to the conversation's collection, creating it if needed.

    A collection registered meanwhile (a turn, another page of the import) wins:
    the one created here is deleted, so no stored document is orphaned.
    """
    store = document_store_backend(collection_id=conversation.collection_id)
    if conversation.collection_id:
        return store
    store.create_collection(name=f"conversation-{conversation.pk}")
    if ChatConversation.objects.filter(pk=conversation.pk, collection_id__isnull=True).update(
        collection_id=str(store.collection_id), updated_at=timezone.now()
    ):
        return store
    try:
        store.delete_collection()
    except Exception:  # pylint: disable=broad-except
        logger.exception("snapshot_collection_delete_failed", conversation_id=conversation.pk)
    conversation.refresh_from_db(fields=["collection_id"])
    return document_store_backend(collection_id=conversation.collection_id)


def _prepare(attachment: ChatConversationAttachment):
    """Return the backend and user sub to index with; None to leave it to the next turn.

    Raises:
        ChatConversation.DoesNotExist: the conversation was deleted.
    """
    conversation = ChatConversation.objects.get(pk=attachment.conversation_id)
    if conversation.index_state in _REINDEXED_BY_NEXT_TURN:
        logger.info(
            "snapshot_index_deferred",
            attachment_id=attachment.pk,
            index_state=conversation.index_state,
        )
        return None
    return _bind_collection(conversation), attachment.uploaded_by.sub


def _parse_and_store(store, attachment: ChatConversationAttachment, user_sub: str):
    """Read the snapshot from storage and store it in the backend (no database access)."""
    with default_storage.open(attachment.key, "rb") as file:
        content = file.read()
    return parse_and_store_with_retry(
        store,
        name=attachment.file_name,
        content_type=attachment.content_type,
        content=content,
        user_sub=user_sub,
    )


async def index_snapshot(attachment: ChatConversationAttachment) -> None:
    """Parse and store a Docs snapshot in its conversation's collection.

    A conversation whose collection was de-indexed, or is being rebuilt, is left
    alone: the snapshot stays unindexed and the next turn's re-index adds it.

    Raises:
        SnapshotIndexingError: the backend returned no document id.
        ChatConversation.DoesNotExist: the conversation was deleted.
        Exception: whatever the parser or the backend raised.
    """
    prepared = await sync_to_async(_prepare)(attachment)
    if prepared is None:
        return
    store, user_sub = prepared
    # Off the database thread: parsing can take a while.
    _, rag_document_id = await asyncio.to_thread(_parse_and_store, store, attachment, user_sub)
    if not rag_document_id:
        raise SnapshotIndexingError(attachment.pk)

    await ChatConversationAttachment.objects.filter(pk=attachment.pk).aupdate(
        rag_document_id=rag_document_id, is_indexed=True, updated_at=timezone.now()
    )
    await ChatConversation.objects.filter(
        pk=attachment.conversation_id, index_state=CollectionIndexState.UNINDEXED
    ).aupdate(index_state=CollectionIndexState.INDEXED, updated_at=timezone.now())
