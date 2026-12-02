"""Unit tests for chat conversation deletion in the chat API view."""

import logging
from unittest import mock

from django.db import transaction

import httpx
import pytest
import respx
from botocore.exceptions import ClientError
from rest_framework import status

from core.factories import UserFactory

from chat.factories import ChatConversationAttachmentFactory, ChatConversationFactory
from chat.models import ChatConversation

pytestmark = pytest.mark.django_db(transaction=True)


@pytest.fixture(name="albert_settings")
def fixture_albert_settings(settings):
    """Configure Albert backend so collection cleanup hits a known URL."""
    return settings


def test_delete_conversation(api_client):
    """Test deleting a chat conversation as the owner."""
    chat_conversation = ChatConversationFactory()
    api_client.force_login(chat_conversation.owner)
    response = api_client.delete(f"/api/v1.0/chats/{chat_conversation.pk}/")

    assert response.status_code == status.HTTP_204_NO_CONTENT

    # Verify deletion in database
    assert not ChatConversation.objects.filter(id=chat_conversation.pk).exists()


def test_delete_other_user_conversation_fails(api_client):
    """Test that deleting another user's conversation returns a 404 error."""
    chat_conversation = ChatConversationFactory()
    other_user = UserFactory()
    api_client.force_login(other_user)
    response = api_client.delete(f"/api/v1.0/chats/{chat_conversation.pk}/")

    assert response.status_code == status.HTTP_404_NOT_FOUND

    # Verify conversation still exists
    assert ChatConversation.objects.filter(id=chat_conversation.pk).exists()


def test_delete_conversation_anonymous(api_client):
    """Test deleting a conversation as an anonymous user returns a 401 error."""
    chat_conversation = ChatConversationFactory()
    response = api_client.delete(f"/api/v1.0/chats/{chat_conversation.pk}/")

    assert response.status_code == status.HTTP_401_UNAUTHORIZED

    # Verify conversation still exists
    assert ChatConversation.objects.filter(id=chat_conversation.pk).exists()


@respx.mock
def test_delete_conversation_drops_rag_collection(api_client, albert_settings):
    """Deleting a conversation removes its RAG collection on the backend."""
    conversation = ChatConversationFactory(collection_id="11")
    delete_mock = respx.delete(f"{albert_settings.ALBERT_API_URL}/v1/collections/11").mock(
        return_value=httpx.Response(status.HTTP_204_NO_CONTENT)
    )

    api_client.force_login(conversation.owner)
    response = api_client.delete(f"/api/v1.0/chats/{conversation.pk}/")

    assert response.status_code == status.HTTP_204_NO_CONTENT
    assert delete_mock.call_count == 1
    assert not ChatConversation.objects.filter(id=conversation.pk).exists()


@respx.mock
def test_rolled_back_delete_preserves_external_data(api_client, albert_settings):
    """An outer rollback must preserve the conversation, collection, and attachment."""
    conversation = ChatConversationFactory(collection_id="11")
    attachment = ChatConversationAttachmentFactory(conversation=conversation)
    delete_mock = respx.delete(f"{albert_settings.ALBERT_API_URL}/v1/collections/11").mock(
        return_value=httpx.Response(status.HTTP_204_NO_CONTENT)
    )
    api_client.force_login(conversation.owner)

    with mock.patch("chat.views.helpers.default_storage.delete") as storage_delete:
        with transaction.atomic():
            response = api_client.delete(f"/api/v1.0/chats/{conversation.pk}/")
            assert response.status_code == status.HTTP_204_NO_CONTENT
            assert not ChatConversation.objects.filter(id=conversation.pk).exists()
            transaction.set_rollback(True)

    assert ChatConversation.objects.filter(id=conversation.pk).exists()
    assert conversation.attachments.filter(pk=attachment.pk).exists()
    assert not delete_mock.called
    storage_delete.assert_not_called()


@respx.mock
def test_delete_conversation_without_collection_skips_backend(api_client, albert_settings):
    """A conversation that never indexed anything must not call the RAG backend."""
    conversation = ChatConversationFactory(collection_id=None)
    delete_mock = respx.delete(f"{albert_settings.ALBERT_API_URL}/v1/collections/anything").mock(
        return_value=httpx.Response(status.HTTP_204_NO_CONTENT)
    )

    api_client.force_login(conversation.owner)
    response = api_client.delete(f"/api/v1.0/chats/{conversation.pk}/")

    assert response.status_code == status.HTTP_204_NO_CONTENT
    assert delete_mock.call_count == 0


@respx.mock
def test_delete_conversation_succeeds_when_backend_fails(api_client, albert_settings, caplog):
    """A backend failure must be logged but must not block the conversation delete."""
    conversation = ChatConversationFactory(collection_id="11")
    respx.delete(f"{albert_settings.ALBERT_API_URL}/v1/collections/11").mock(
        return_value=httpx.Response(status.HTTP_500_INTERNAL_SERVER_ERROR)
    )
    caplog.set_level(logging.ERROR, logger="chat.views")

    api_client.force_login(conversation.owner)
    response = api_client.delete(f"/api/v1.0/chats/{conversation.pk}/")

    assert response.status_code == status.HTTP_204_NO_CONTENT
    assert not ChatConversation.objects.filter(id=conversation.pk).exists()
    [record] = [r for r in caplog.records if r.name == "chat.views.conversations"]
    assert record.msg["event"] == "rag_collection_delete_failed"
    assert record.msg["collection_id"] == "11"


def test_delete_conversation_cleans_up_s3_blobs(api_client):
    """Deleting a conversation removes its attachments' S3 blobs, companion included."""
    conversation = ChatConversationFactory()
    original = ChatConversationAttachmentFactory(
        conversation=conversation,
        uploaded_by=conversation.owner,
        file_name="paper.pdf",
        content_type="application/pdf",
    )
    companion = ChatConversationAttachmentFactory(
        conversation=conversation,
        uploaded_by=conversation.owner,
        key=f"{original.key}.md",
        file_name="paper.pdf.md",
        content_type="text/markdown",
        conversion_from=original.key,
    )
    api_client.force_login(conversation.owner)

    with mock.patch("chat.views.helpers.default_storage.delete") as storage_delete:
        response = api_client.delete(f"/api/v1.0/chats/{conversation.pk}/")

    assert response.status_code == status.HTTP_204_NO_CONTENT
    deleted_keys = sorted(call.args[0] for call in storage_delete.call_args_list)
    assert deleted_keys == sorted([original.key, companion.key])


def test_delete_conversation_dedupes_legacy_shared_s3_key(api_client):
    """Historical companions share their key with the original.

    The bulk delete must dedupe to a single S3 call per unique key.
    """
    conversation = ChatConversationFactory()
    original = ChatConversationAttachmentFactory(
        conversation=conversation,
        uploaded_by=conversation.owner,
        file_name="paper.pdf",
        content_type="application/pdf",
    )
    ChatConversationAttachmentFactory(
        conversation=conversation,
        uploaded_by=conversation.owner,
        key=original.key,  # historical companion shares the original's S3 key
        file_name="paper.pdf.md",
        content_type="text/markdown",
        conversion_from=original.key,
    )
    other = ChatConversationAttachmentFactory(
        conversation=conversation,
        uploaded_by=conversation.owner,
        file_name="notes.md",
        content_type="text/markdown",
    )
    api_client.force_login(conversation.owner)

    with mock.patch("chat.views.helpers.default_storage.delete") as storage_delete:
        response = api_client.delete(f"/api/v1.0/chats/{conversation.pk}/")

    assert response.status_code == status.HTTP_204_NO_CONTENT
    assert storage_delete.call_count == 2  # one call per unique key, companion deduped
    deleted_keys = {call.args[0] for call in storage_delete.call_args_list}
    assert deleted_keys == {original.key, other.key}


def test_delete_conversation_tolerates_s3_failure(api_client, caplog):
    """An S3 cleanup error is logged but never blocks the conversation delete."""
    conversation = ChatConversationFactory()
    ChatConversationAttachmentFactory(
        conversation=conversation,
        uploaded_by=conversation.owner,
        file_name="boom.txt",
        content_type="text/plain",
    )
    api_client.force_login(conversation.owner)
    caplog.set_level(logging.ERROR, logger="chat.views")

    with mock.patch(
        "chat.views.helpers.default_storage.delete",
        side_effect=ClientError({"Error": {"Code": "InternalError"}}, "DeleteObject"),
    ):
        response = api_client.delete(f"/api/v1.0/chats/{conversation.pk}/")

    assert response.status_code == status.HTTP_204_NO_CONTENT
    assert not ChatConversation.objects.filter(id=conversation.pk).exists()
    assert "s3_object_delete_failed" in [
        r.msg["event"] for r in caplog.records if r.name == "chat.views.helpers"
    ]
