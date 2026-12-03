"""Deleting a user account applies the access-loss rule to their projects."""

from unittest import mock

from django.conf import settings
from django.contrib.auth import get_user_model

import httpx
import pytest
import respx

from core.factories import UserFactory

from chat.factories import (
    ChatConversationFactory,
    ChatProjectAccessFactory,
    ChatProjectAttachmentFactory,
    ChatProjectFactory,
)
from chat.models import ChatConversation, ChatProject, ProjectRoleChoices

pytestmark = pytest.mark.django_db

User = get_user_model()


def test_deleting_the_last_owner_deletes_the_project():
    """Members keep their conversations, moved to "Your chats"."""
    project = ChatProjectFactory()
    access = ChatProjectAccessFactory(project=project, role=ProjectRoleChoices.ADMIN)
    member_conversation = ChatConversationFactory(owner=access.user, project=project)

    project.owner.delete()

    assert not ChatProject.objects.filter(pk=project.pk).exists()
    assert ChatConversation.objects.get(pk=member_conversation.pk).project_id is None


@respx.mock
def test_deleting_the_last_owner_cleans_up_project_files():
    """The project's RAG collection and S3 blobs go with it."""
    project = ChatProjectFactory(collection_id="42")
    attachment = ChatProjectAttachmentFactory(project=project, uploaded_by=project.owner)
    collection_delete = respx.delete(f"{settings.ALBERT_API_URL}/v1/collections/42").mock(
        return_value=httpx.Response(204)
    )

    with mock.patch("chat.services.storage.default_storage.delete") as storage_delete:
        project.owner.delete()

    assert collection_delete.call_count == 1
    assert [call.args[0] for call in storage_delete.call_args_list] == [attachment.key]


def test_deleting_an_owner_with_another_owner_keeps_the_project():
    """The project lives on; only the deleted owner's access goes away."""
    project = ChatProjectFactory()
    co_owner = ChatProjectAccessFactory(project=project, role=ProjectRoleChoices.OWNER)
    member_conversation = ChatConversationFactory(owner=co_owner.user, project=project)
    attachment = ChatProjectAttachmentFactory(project=project, uploaded_by=project.owner)

    project.owner.delete()

    project.refresh_from_db()
    assert project.owner_id is None
    attachment.refresh_from_db()
    assert attachment.uploaded_by_id is None
    assert list(project.accesses.values_list("user", flat=True)) == [co_owner.user_id]
    assert ChatConversation.objects.get(pk=member_conversation.pk).project_id == project.pk


def test_deleting_a_member_keeps_the_project():
    """A member's account deletion only removes their access."""
    project = ChatProjectFactory()
    access = ChatProjectAccessFactory(project=project)

    access.user.delete()

    assert list(project.accesses.values_list("user", flat=True)) == [project.owner_id]


def test_bulk_deleting_users_applies_the_rule():
    """The admin's bulk delete goes through the same rule."""
    project = ChatProjectFactory()
    access = ChatProjectAccessFactory(project=project)
    member_conversation = ChatConversationFactory(owner=access.user, project=project)
    other_user = UserFactory()

    User.objects.filter(pk__in=[project.owner_id, other_user.pk]).delete()

    assert not ChatProject.objects.filter(pk=project.pk).exists()
    assert ChatConversation.objects.get(pk=member_conversation.pk).project_id is None
