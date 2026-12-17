"""Unit tests for project deletion in the chat API view."""

import logging

from django.core.files.base import ContentFile
from django.core.files.storage import default_storage

import httpx
import pytest
import respx
from rest_framework import status

from core.factories import UserFactory

from chat.factories import (
    ChatConversationFactory,
    ChatProjectAttachmentFactory,
    ChatProjectFactory,
)
from chat.models import ChatConversation, ChatProject
from chat.presentation_storage import store_deck

pytestmark = pytest.mark.django_db


@pytest.fixture(name="albert_settings")
def fixture_albert_settings(settings):
    """Configure Albert backend so collection cleanup hits a known URL."""
    return settings


def test_delete_project(api_client):
    """Test deleting a project as the owner."""
    project = ChatProjectFactory()
    api_client.force_login(project.owner)
    response = api_client.delete(f"/api/v1.0/projects/{project.pk}/")

    assert response.status_code == status.HTTP_204_NO_CONTENT

    # Verify deletion in database
    assert not ChatProject.objects.filter(id=project.pk).exists()


def test_delete_project_deletes_related_conversations(api_client):
    """Test that deleting a project also deletes its conversations."""
    project = ChatProjectFactory(number_of_conversations=2)
    conversation_pks = list(project.conversations.values_list("pk", flat=True))
    api_client.force_login(project.owner)
    response = api_client.delete(f"/api/v1.0/projects/{project.pk}/")

    assert response.status_code == status.HTTP_204_NO_CONTENT
    assert not ChatProject.objects.filter(id=project.pk).exists()
    assert not ChatConversation.objects.filter(pk__in=conversation_pks).exists()


def test_delete_project_does_not_affect_other_conversations(api_client):
    """Test that deleting a project does not delete conversations from other projects."""
    project = ChatProjectFactory(number_of_conversations=1)
    other_project = ChatProjectFactory(owner=project.owner, number_of_conversations=1)
    other_conversation = other_project.conversations.get()

    api_client.force_login(project.owner)
    response = api_client.delete(f"/api/v1.0/projects/{project.pk}/")

    assert response.status_code == status.HTTP_204_NO_CONTENT
    assert ChatConversation.objects.filter(pk=other_conversation.pk).exists()


def test_delete_other_user_project_fails(api_client):
    """Test that deleting another user's project returns a 404 error."""
    project = ChatProjectFactory()
    other_user = UserFactory()
    api_client.force_login(other_user)
    response = api_client.delete(f"/api/v1.0/projects/{project.pk}/")

    assert response.status_code == status.HTTP_404_NOT_FOUND

    # Verify project still exists
    assert ChatProject.objects.filter(id=project.pk).exists()


def test_delete_project_user_anonymous(api_client):
    """Test deleting a project as an anonymous user returns a 401 error."""
    project = ChatProjectFactory()
    response = api_client.delete(f"/api/v1.0/projects/{project.pk}/")

    assert response.status_code == status.HTTP_401_UNAUTHORIZED

    # Verify project still exists
    assert ChatProject.objects.filter(id=project.pk).exists()


@respx.mock
def test_delete_project_drops_rag_collection(api_client, albert_settings):
    """Deleting a project removes its RAG collection on the backend."""
    project = ChatProjectFactory(collection_id="42")
    delete_mock = respx.delete(f"{albert_settings.ALBERT_API_URL}/v1/collections/42").mock(
        return_value=httpx.Response(status.HTTP_204_NO_CONTENT)
    )

    api_client.force_login(project.owner)
    response = api_client.delete(f"/api/v1.0/projects/{project.pk}/")

    assert response.status_code == status.HTTP_204_NO_CONTENT
    assert delete_mock.call_count == 1
    assert not ChatProject.objects.filter(id=project.pk).exists()


@respx.mock
def test_delete_project_without_collection_skips_backend(api_client, albert_settings):
    """A project that never indexed anything must not call the RAG backend."""
    project = ChatProjectFactory(collection_id=None)
    delete_mock = respx.delete(f"{albert_settings.ALBERT_API_URL}/v1/collections/anything").mock(
        return_value=httpx.Response(status.HTTP_204_NO_CONTENT)
    )

    api_client.force_login(project.owner)
    response = api_client.delete(f"/api/v1.0/projects/{project.pk}/")

    assert response.status_code == status.HTTP_204_NO_CONTENT
    assert delete_mock.call_count == 0
    assert not ChatProject.objects.filter(id=project.pk).exists()


@respx.mock
def test_delete_project_succeeds_when_backend_fails(api_client, albert_settings, caplog):
    """A backend failure must be logged but must not block the project delete."""
    project = ChatProjectFactory(collection_id="42")
    respx.delete(f"{albert_settings.ALBERT_API_URL}/v1/collections/42").mock(
        return_value=httpx.Response(status.HTTP_500_INTERNAL_SERVER_ERROR)
    )
    caplog.set_level(logging.ERROR, logger="chat.views")

    api_client.force_login(project.owner)
    response = api_client.delete(f"/api/v1.0/projects/{project.pk}/")

    assert response.status_code == status.HTTP_204_NO_CONTENT
    assert not ChatProject.objects.filter(id=project.pk).exists()
    [record] = [r for r in caplog.records if r.name == "chat.views.projects"]
    assert record.msg["event"] == "rag_collection_delete_failed"
    assert record.msg["collection_id"] == "42"


def test_delete_project_deletes_its_files_and_its_conversations_files(
    api_client, django_capture_on_commit_callbacks
):
    """The project's attachments and its conversations' files go with the project."""
    project = ChatProjectFactory()
    conversation = ChatConversationFactory(owner=project.owner, project=project)
    keys = [
        default_storage.save(
            ChatProjectAttachmentFactory(project=project, file_name="a.txt").key,
            ContentFile(b"project attachment"),
        ),
        store_deck(str(conversation.pk), b"deck"),
    ]
    api_client.force_login(project.owner)

    with django_capture_on_commit_callbacks(execute=True):
        response = api_client.delete(f"/api/v1.0/projects/{project.pk}/")

    assert response.status_code == status.HTTP_204_NO_CONTENT
    assert not any(default_storage.exists(key) for key in keys)
