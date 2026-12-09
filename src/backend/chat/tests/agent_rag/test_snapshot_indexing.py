"""Tests for the indexing of a Docs snapshot from a worker."""

from unittest.mock import MagicMock, patch

from django.core.files.base import ContentFile
from django.core.files.storage import default_storage

import pytest
from asgiref.sync import sync_to_async

from chat import models
from chat.agent_rag import snapshot_indexing
from chat.enums import CollectionIndexState
from chat.factories import ChatConversationAttachmentFactory, ChatConversationFactory

pytestmark = pytest.mark.django_db(transaction=True)


@pytest.fixture(name="backend")
def backend_fixture():
    """A RAG backend class whose instances share one mock."""
    store = MagicMock()
    store.collection_id = None

    def bind(collection_id=None, **_kwargs):
        store.collection_id = collection_id
        return store

    def create_collection(name):
        store.collection_id = "col-new"
        store.created_name = name
        return "col-new"

    store.create_collection.side_effect = create_collection
    store.parse_and_store_document.return_value = ("parsed", "rag-1")
    backend_class = MagicMock(side_effect=bind)
    with patch.object(snapshot_indexing, "document_store_backend", backend_class):
        yield store


@sync_to_async
def _snapshot(**conversation_fields):
    conversation = ChatConversationFactory(**conversation_fields)
    key = default_storage.save(f"{conversation.pk}/attachments/page.md", ContentFile(b"# Page"))
    return ChatConversationAttachmentFactory(
        conversation=conversation,
        key=key,
        file_name="Page.md",
        content_type="text/markdown",
        upload_state=models.AttachmentStatus.READY,
        docs_document_id="0b8f1e9a-3c5d-4e2f-9a1b-7c6d5e4f3a21",
    )


@pytest.mark.asyncio
async def test_index_snapshot_creates_the_collection(backend):
    """The first snapshot of a conversation creates its collection."""
    snapshot = await _snapshot()

    await snapshot_indexing.index_snapshot(snapshot)

    conversation = await models.ChatConversation.objects.aget(pk=snapshot.conversation_id)
    assert conversation.collection_id == "col-new"
    assert conversation.index_state == CollectionIndexState.INDEXED
    assert backend.created_name == f"conversation-{conversation.pk}"
    await snapshot.arefresh_from_db()
    assert snapshot.rag_document_id == "rag-1"
    assert snapshot.is_indexed is True
    _, kwargs = backend.parse_and_store_document.call_args
    assert kwargs["content"] == b"# Page"
    assert kwargs["name"] == "Page.md"
    assert kwargs["content_type"] == "text/markdown"


@pytest.mark.asyncio
async def test_index_snapshot_reuses_the_collection(backend):
    """An indexed conversation keeps its collection."""
    snapshot = await _snapshot(collection_id="col-1", index_state=CollectionIndexState.INDEXED)

    await snapshot_indexing.index_snapshot(snapshot)

    backend.create_collection.assert_not_called()
    assert backend.collection_id == "col-1"
    await snapshot.arefresh_from_db()
    assert snapshot.rag_document_id == "rag-1"


@pytest.mark.asyncio
async def test_index_snapshot_keeps_a_concurrent_collection(backend):
    """A collection registered meanwhile wins; ours is deleted."""
    snapshot = await _snapshot()

    def create_and_lose(**_kwargs):
        models.ChatConversation.objects.filter(pk=snapshot.conversation_id).update(
            collection_id="col-winner"
        )
        backend.collection_id = "col-loser"
        return "col-loser"

    backend.create_collection.side_effect = create_and_lose

    await snapshot_indexing.index_snapshot(snapshot)

    backend.delete_collection.assert_called_once()
    conversation = await models.ChatConversation.objects.aget(pk=snapshot.conversation_id)
    assert conversation.collection_id == "col-winner"
    assert backend.collection_id == "col-winner"


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "state",
    [CollectionIndexState.DEINDEXED, CollectionIndexState.ERROR, CollectionIndexState.INDEXING],
)
async def test_index_snapshot_leaves_a_deindexed_conversation_to_the_next_turn(backend, state):
    """A conversation being or to be rebuilt gets the snapshot from the next turn's re-index."""
    snapshot = await _snapshot(index_state=state)

    await snapshot_indexing.index_snapshot(snapshot)

    backend.parse_and_store_document.assert_not_called()
    await snapshot.arefresh_from_db()
    assert not snapshot.is_indexed


@pytest.mark.asyncio
async def test_index_snapshot_without_document_id_fails(backend):
    """A backend that returns no id is a failure, not an indexed snapshot."""
    backend.parse_and_store_document.return_value = ("parsed", None)
    snapshot = await _snapshot(collection_id="col-1", index_state=CollectionIndexState.INDEXED)

    with pytest.raises(snapshot_indexing.SnapshotIndexingError):
        await snapshot_indexing.index_snapshot(snapshot)

    await snapshot.arefresh_from_db()
    assert not snapshot.is_indexed
