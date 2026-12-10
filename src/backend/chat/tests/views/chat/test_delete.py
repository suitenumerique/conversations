"""Unit tests for chat conversation deletion in the chat API view."""

import logging

from django.core.files.base import ContentFile
from django.core.files.storage import default_storage

import httpx
import pytest
import respx
from rest_framework import status

from core.factories import UserFactory

from chat.factories import ChatConversationAttachmentFactory, ChatConversationFactory
from chat.models import ChatConversation
from chat.presentation_storage import store_deck

pytestmark = pytest.mark.django_db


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


def test_delete_conversation_deletes_its_files(api_client, django_capture_on_commit_callbacks):
    """Attachments and generated decks go with their conversation, not another's."""
    conversation = ChatConversationFactory()
    other_conversation = ChatConversationFactory(owner=conversation.owner)
    attachment_key = default_storage.save(
        ChatConversationAttachmentFactory(conversation=conversation, file_name="a.txt").key,
        ContentFile(b"attachment"),
    )
    deck_key = store_deck(str(conversation.pk), b"deck")
    other_deck_key = store_deck(str(other_conversation.pk), b"other deck")
    api_client.force_login(conversation.owner)

    with django_capture_on_commit_callbacks(execute=True):
        response = api_client.delete(f"/api/v1.0/chats/{conversation.pk}/")

    assert response.status_code == status.HTTP_204_NO_CONTENT
    assert not default_storage.exists(attachment_key)
    assert not default_storage.exists(deck_key)
    assert default_storage.exists(other_deck_key)
    default_storage.delete(other_deck_key)
