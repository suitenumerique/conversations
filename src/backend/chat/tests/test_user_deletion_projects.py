"""Deleting a user account applies the access-loss rule to their projects."""

from unittest import mock

from django.conf import settings
from django.contrib.auth import get_user_model
from django.core.files.base import ContentFile
from django.core.files.storage import default_storage
from django.db import connection, transaction
from django.test.utils import CaptureQueriesContext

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
from chat.services import project_accesses

pytestmark = pytest.mark.django_db

User = get_user_model()


def test_deleting_the_last_owner_deletes_the_project(django_capture_on_commit_callbacks):
    """Members keep their conversations, moved to "Your chats"."""
    project = ChatProjectFactory()
    access = ChatProjectAccessFactory(project=project, role=ProjectRoleChoices.ADMIN)
    member_conversation = ChatConversationFactory(owner=access.user, project=project)

    with django_capture_on_commit_callbacks(execute=True):
        project.owner.delete()

    assert not ChatProject.objects.filter(pk=project.pk).exists()
    assert ChatConversation.objects.get(pk=member_conversation.pk).project_id is None


@respx.mock
def test_deleting_the_last_owner_cleans_up_project_files(django_capture_on_commit_callbacks):
    """The project's RAG collection and S3 blobs go with it."""
    project = ChatProjectFactory(collection_id="42")
    attachment = ChatProjectAttachmentFactory(project=project, uploaded_by=project.owner)
    default_storage.save(attachment.key, ContentFile(b"project file"))
    collection_delete = respx.delete(f"{settings.ALBERT_API_URL}/v1/collections/42").mock(
        return_value=httpx.Response(204)
    )

    with django_capture_on_commit_callbacks(execute=True):
        project.owner.delete()

    assert collection_delete.call_count == 1
    assert not default_storage.exists(attachment.key)


def test_deleting_an_owner_with_another_owner_keeps_the_project(
    django_capture_on_commit_callbacks,
):
    """The project lives on; only the deleted owner's access goes away."""
    project = ChatProjectFactory()
    co_owner = ChatProjectAccessFactory(project=project, role=ProjectRoleChoices.OWNER)
    member_conversation = ChatConversationFactory(owner=co_owner.user, project=project)
    attachment = ChatProjectAttachmentFactory(project=project, uploaded_by=project.owner)

    with django_capture_on_commit_callbacks(execute=True):
        project.owner.delete()

    project.refresh_from_db()
    assert project.owner_id is None
    attachment.refresh_from_db()
    assert attachment.uploaded_by_id is None
    assert list(project.accesses.values_list("user", flat=True)) == [co_owner.user_id]
    assert ChatConversation.objects.get(pk=member_conversation.pk).project_id == project.pk


def test_deleting_an_owner_locks_the_projects_they_own():
    """A co-owner's demotion waits for the deletion, then finds itself the last owner."""
    owned = ChatProjectFactory()
    ChatProjectAccessFactory(project=owned, role=ProjectRoleChoices.OWNER)
    joined = ChatProjectFactory()
    ChatProjectAccessFactory(project=joined, user=owned.owner, role=ProjectRoleChoices.MEMBER)

    with CaptureQueriesContext(connection) as queries:
        owned.owner.delete()

    locks = [q["sql"] for q in queries.captured_queries if "FOR UPDATE" in q["sql"]]
    assert [
        ('"chat_chatproject"' in sql, owned.pk.hex in sql, joined.pk.hex in sql) for sql in locks
    ] == [(True, True, False)]


def test_deleting_a_member_keeps_the_project():
    """A member's account deletion only removes their access."""
    project = ChatProjectFactory()
    access = ChatProjectAccessFactory(project=project)

    access.user.delete()

    assert list(project.accesses.values_list("user", flat=True)) == [project.owner_id]


def test_bulk_deleting_users_applies_the_rule(django_capture_on_commit_callbacks):
    """The admin's bulk delete goes through the same rule."""
    project = ChatProjectFactory()
    access = ChatProjectAccessFactory(project=project)
    member_conversation = ChatConversationFactory(owner=access.user, project=project)
    other_user = UserFactory()

    with django_capture_on_commit_callbacks(execute=True):
        User.objects.filter(pk__in=[project.owner_id, other_user.pk]).delete()

    assert not ChatProject.objects.filter(pk=project.pk).exists()
    assert ChatConversation.objects.get(pk=member_conversation.pk).project_id is None


def test_bulk_deleting_every_owner_deletes_the_project(django_capture_on_commit_callbacks):
    """Co-owners deleted together leave no owner: the project goes too.

    Each owner's deletion sees the other still there: only once both are gone
    can the project be found without an owner.
    """
    project = ChatProjectFactory()
    co_owner = ChatProjectAccessFactory(project=project, role=ProjectRoleChoices.OWNER)
    member = ChatProjectAccessFactory(project=project, role=ProjectRoleChoices.MEMBER)
    member_conversation = ChatConversationFactory(owner=member.user, project=project)

    with django_capture_on_commit_callbacks(execute=True):
        User.objects.filter(pk__in=[project.owner_id, co_owner.user_id]).delete()

    assert not ChatProject.objects.filter(pk=project.pk).exists()
    assert ChatConversation.objects.get(pk=member_conversation.pk).project_id is None


@respx.mock
def test_rolled_back_deletion_keeps_the_project_files(django_capture_on_commit_callbacks):
    """Files and collection are only deleted once the account deletion is committed."""
    project = ChatProjectFactory(collection_id="42")
    attachment = ChatProjectAttachmentFactory(project=project, uploaded_by=project.owner)
    default_storage.save(attachment.key, ContentFile(b"project file"))
    collection_delete = respx.delete(f"{settings.ALBERT_API_URL}/v1/collections/42").mock(
        return_value=httpx.Response(204)
    )

    with (
        django_capture_on_commit_callbacks(execute=True),
        pytest.raises(RuntimeError),
        transaction.atomic(),
    ):
        project.owner.delete()
        raise RuntimeError("the deletion fails after the user row is gone")

    assert ChatProject.objects.filter(pk=project.pk).exists()
    assert collection_delete.call_count == 0
    assert default_storage.exists(attachment.key)
    default_storage.delete(attachment.key)


def test_a_failed_project_deletion_does_not_stop_the_others(django_capture_on_commit_callbacks):
    """Each ownerless project is deleted on its own: one failure leaves the rest gone."""
    failing = ChatProjectFactory()
    other = ChatProjectFactory(owner=failing.owner)
    real_delete = ChatProject.delete

    def delete(project, *args, **kwargs):
        if project.pk == failing.pk:
            raise RuntimeError("database unavailable")
        return real_delete(project, *args, **kwargs)

    with (
        mock.patch.object(ChatProject, "delete", autospec=True, side_effect=delete),
        django_capture_on_commit_callbacks(execute=True),
    ):
        failing.owner.delete()

    assert ChatProject.objects.filter(pk=failing.pk).exists()
    assert not ChatProject.objects.filter(pk=other.pk).exists()


def test_a_project_that_gained_an_owner_meanwhile_is_kept(django_capture_on_commit_callbacks):
    """An owner who joined between the ownerless lookup and the deletion keeps the project."""
    project = ChatProjectFactory()
    successor = UserFactory()
    select_for_update = ChatProject.objects.select_for_update

    def owner_joins_first(*args, **kwargs):
        ChatProjectAccessFactory(project=project, user=successor, role=ProjectRoleChoices.OWNER)
        return select_for_update(*args, **kwargs)

    with django_capture_on_commit_callbacks(execute=False) as callbacks:
        project.owner.delete()
    with mock.patch.object(ChatProject.objects, "select_for_update", side_effect=owner_joins_first):
        for callback in callbacks:
            callback()

    assert ChatProject.objects.filter(pk=project.pk).exists()
    assert project.accesses.filter(user=successor, role=ProjectRoleChoices.OWNER).exists()


def test_a_failed_cleanup_does_not_skip_the_other_users(django_capture_on_commit_callbacks):
    """In a bulk delete, one user's failed cleanup leaves the others' to run."""
    first, second = ChatProjectFactory(), ChatProjectFactory()
    real_cleanup = project_accesses._delete_ownerless_projects  # pylint: disable=protected-access
    calls = []

    def cleanup(project_ids):
        calls.append(project_ids)
        if len(calls) == 1:
            raise RuntimeError("database unavailable")
        real_cleanup(project_ids)

    with (
        mock.patch.object(project_accesses, "_delete_ownerless_projects", side_effect=cleanup),
        django_capture_on_commit_callbacks(execute=True),
    ):
        User.objects.filter(pk__in=[first.owner.pk, second.owner.pk]).delete()

    assert len(calls) == 2
    assert ChatProject.objects.filter(pk__in=[first.pk, second.pk]).count() == 1
