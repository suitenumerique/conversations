"""Unit tests for project deletion in the chat API view."""

import logging
from unittest import mock

from django.core.files.base import ContentFile
from django.core.files.storage import default_storage
from django.db import DatabaseError

import httpx
import pytest
import respx
from rest_framework import status

from core.factories import UserFactory

from chat.factories import (
    ChatConversationFactory,
    ChatProjectAccessFactory,
    ChatProjectAttachmentFactory,
    ChatProjectFactory,
)
from chat.models import (
    ChatConversation,
    ChatProject,
    ChatProjectAccess,
    ProjectRoleChoices,
)
from chat.presentation_storage import store_deck
from chat.services.project_accesses import NotAllowedError, delete_project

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


def test_delete_project_keeps_its_conversations(api_client):
    """Deleting a project, even unshared, moves its conversations to "Your chats"."""
    project = ChatProjectFactory(number_of_conversations=2)
    conversation_pks = sorted(project.conversations.values_list("pk", flat=True))
    api_client.force_login(project.owner)
    response = api_client.delete(f"/api/v1.0/projects/{project.pk}/")

    assert response.status_code == status.HTTP_204_NO_CONTENT
    assert not ChatProject.objects.filter(id=project.pk).exists()
    assert (
        sorted(
            ChatConversation.objects.filter(pk__in=conversation_pks, project=None).values_list(
                "pk", flat=True
            )
        )
        == conversation_pks
    )


def test_delete_shared_project_keeps_every_member_conversation(api_client):
    """Every member's conversations survive the project and leave its context."""
    project = ChatProjectFactory()
    access = ChatProjectAccessFactory(project=project, role=ProjectRoleChoices.ADMIN)
    member_conversation = ChatConversationFactory(owner=access.user, project=project)
    owner_conversation = ChatConversationFactory(owner=project.owner, project=project)
    api_client.force_login(project.owner)

    response = api_client.delete(f"/api/v1.0/projects/{project.pk}/")

    assert response.status_code == status.HTTP_204_NO_CONTENT
    assert [
        ChatConversation.objects.get(pk=c.pk).project_id
        for c in (member_conversation, owner_conversation)
    ] == [None, None]
    assert not ChatProjectAccess.objects.filter(project_id=project.pk).exists()


@respx.mock
def test_delete_project_keeps_conversation_collections(api_client, albert_settings):
    """Only the project's own collection is dropped; a conversation keeps its own."""
    project = ChatProjectFactory(collection_id="42")
    ChatConversationFactory(owner=project.owner, project=project, collection_id="7")
    project_delete = respx.delete(f"{albert_settings.ALBERT_API_URL}/v1/collections/42").mock(
        return_value=httpx.Response(status.HTTP_204_NO_CONTENT)
    )
    conversation_delete = respx.delete(f"{albert_settings.ALBERT_API_URL}/v1/collections/7").mock(
        return_value=httpx.Response(status.HTTP_204_NO_CONTENT)
    )
    api_client.force_login(project.owner)

    response = api_client.delete(f"/api/v1.0/projects/{project.pk}/")

    assert response.status_code == status.HTTP_204_NO_CONTENT
    assert (project_delete.call_count, conversation_delete.call_count) == (1, 0)


def test_delete_project_by_admin_is_forbidden(api_client):
    """Only owners delete a project."""
    project = ChatProjectFactory()
    access = ChatProjectAccessFactory(project=project, role=ProjectRoleChoices.ADMIN)
    api_client.force_login(access.user)

    response = api_client.delete(f"/api/v1.0/projects/{project.pk}/")

    assert response.status_code == status.HTTP_403_FORBIDDEN
    assert ChatProject.objects.filter(id=project.pk).exists()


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
def test_delete_project_keeps_its_collection_when_the_database_fails(api_client, albert_settings):
    """The collection is only dropped once the project is gone from the database."""
    project = ChatProjectFactory(collection_id="42")
    delete_mock = respx.delete(f"{albert_settings.ALBERT_API_URL}/v1/collections/42").mock(
        return_value=httpx.Response(status.HTTP_204_NO_CONTENT)
    )

    api_client.force_login(project.owner)
    with (
        mock.patch.object(ChatProject, "delete", side_effect=DatabaseError),
        pytest.raises(DatabaseError),
    ):
        api_client.delete(f"/api/v1.0/projects/{project.pk}/")

    assert delete_mock.call_count == 0
    assert ChatProject.objects.filter(id=project.pk).exists()


@respx.mock
def test_delete_project_succeeds_when_backend_fails(api_client, albert_settings, caplog):
    """A backend failure must be logged but must not block the project delete."""
    project = ChatProjectFactory(collection_id="42")
    respx.delete(f"{albert_settings.ALBERT_API_URL}/v1/collections/42").mock(
        return_value=httpx.Response(status.HTTP_500_INTERNAL_SERVER_ERROR)
    )
    caplog.set_level(logging.ERROR, logger="chat.services")

    api_client.force_login(project.owner)
    response = api_client.delete(f"/api/v1.0/projects/{project.pk}/")

    assert response.status_code == status.HTTP_204_NO_CONTENT
    assert not ChatProject.objects.filter(id=project.pk).exists()
    [record] = [r for r in caplog.records if r.name == "chat.services.project_accesses"]
    assert record.msg["event"] == "rag_collection_delete_failed"
    assert record.msg["collection_id"] == "42"


def test_delete_project_deletes_its_files_not_its_conversations_files(
    api_client, django_capture_on_commit_callbacks
):
    """The project's attachments go with it; its conversations, kept, keep their files."""
    project = ChatProjectFactory()
    conversation = ChatConversationFactory(owner=project.owner, project=project)
    project_key = default_storage.save(
        ChatProjectAttachmentFactory(project=project, file_name="a.txt").key,
        ContentFile(b"project attachment"),
    )
    deck_key = store_deck(str(conversation.pk), b"deck")
    api_client.force_login(project.owner)

    with django_capture_on_commit_callbacks(execute=True):
        response = api_client.delete(f"/api/v1.0/projects/{project.pk}/")

    assert response.status_code == status.HTTP_204_NO_CONTENT
    assert not default_storage.exists(project_key)
    assert default_storage.exists(deck_key)
    default_storage.delete(deck_key)


def test_delete_project_rechecks_ownership_under_the_lock(django_capture_on_commit_callbacks):
    """An owner demoted by a co-owner since the view checked them cannot delete the project."""
    project = ChatProjectFactory(collection_id="42")
    ChatProjectAccessFactory(project=project, role=ProjectRoleChoices.OWNER)
    project.accesses.filter(user=project.owner).update(role=ProjectRoleChoices.ADMIN)

    with (
        django_capture_on_commit_callbacks() as callbacks,
        pytest.raises(NotAllowedError),
    ):
        delete_project(project, caller=project.owner)

    assert ChatProject.objects.filter(pk=project.pk).exists()
    assert callbacks == []  # its files are kept
