"""Project endpoints enforce the sharing roles (member < admin < owner)."""

import pytest
from rest_framework import status

from core.factories import UserFactory
from core.feature_flags.flags import FeatureToggle

from chat.factories import (
    ChatConversationFactory,
    ChatProjectAccessFactory,
    ChatProjectFactory,
)
from chat.models import ChatProject, ChatProjectAccess, ProjectRoleChoices

pytestmark = pytest.mark.django_db

UPDATE_PAYLOAD = {"title": "renamed", "icon": "folder", "color": "color_1"}


def _project_with(role):
    """Return a project and a user holding `role` on it (owned by someone else)."""
    project = ChatProjectFactory()
    user = UserFactory()
    ChatProjectAccessFactory(project=project, user=user, role=role)
    return project, user


def test_list_member_sees_shared_project_with_its_role(api_client):
    """A shared project is listed for a member, with role, count and abilities."""
    project, member = _project_with(ProjectRoleChoices.MEMBER)
    api_client.force_login(member)

    response = api_client.get("/api/v1.0/projects/")

    assert response.status_code == status.HTTP_200_OK
    [result] = response.json()["results"]
    assert result["id"] == str(project.pk)
    assert result["user_role"] == "member"
    assert result["accesses_count"] == 2
    assert result["abilities"]["update"] is False
    assert result["abilities"]["chat"] is True


def test_list_nests_only_the_callers_conversations(api_client):
    """Conversations stay private to their author inside a shared project."""
    project, member = _project_with(ProjectRoleChoices.MEMBER)
    ChatConversationFactory(project=project, owner=project.owner)
    own = ChatConversationFactory(project=project, owner=member)

    api_client.force_login(member)
    response = api_client.get("/api/v1.0/projects/")

    [result] = response.json()["results"]
    assert [c["id"] for c in result["conversations"]] == [str(own.pk)]


def test_retrieve_nests_only_the_callers_conversations(api_client):
    """The owner does not see a member's conversations either."""
    project, member = _project_with(ProjectRoleChoices.MEMBER)
    ChatConversationFactory(project=project, owner=member)
    own = ChatConversationFactory(project=project, owner=project.owner)

    api_client.force_login(project.owner)
    response = api_client.get(f"/api/v1.0/projects/{project.pk}/")

    assert response.status_code == status.HTTP_200_OK
    assert [c["id"] for c in response.json()["conversations"]] == [str(own.pk)]


def test_conversations_endpoint_never_lists_another_members_conversations(api_client):
    """Filtering the conversation list by a shared project returns only the caller's."""
    project, member = _project_with(ProjectRoleChoices.ADMIN)
    ChatConversationFactory(project=project, owner=project.owner, title="owner's")
    own = ChatConversationFactory(project=project, owner=member)

    api_client.force_login(member)
    by_project = api_client.get(f"/api/v1.0/chats/?project={project.pk}")
    by_title = api_client.get("/api/v1.0/chats/?title=owner")

    assert [c["id"] for c in by_project.json()["results"]] == [str(own.pk)]
    assert by_title.json()["results"] == []


def test_retrieve_another_members_conversation_is_not_found(api_client):
    """A member cannot open a conversation of another member of the same project."""
    project, member = _project_with(ProjectRoleChoices.OWNER)
    conversation = ChatConversationFactory(project=project, owner=project.owner)

    api_client.force_login(member)
    response = api_client.get(f"/api/v1.0/chats/{conversation.pk}/")

    assert response.status_code == status.HTTP_404_NOT_FOUND


def test_retrieve_without_access_is_not_found(api_client):
    """A project the user has no access to does not exist for them."""
    project = ChatProjectFactory()
    api_client.force_login(UserFactory())

    response = api_client.get(f"/api/v1.0/projects/{project.pk}/")

    assert response.status_code == status.HTTP_404_NOT_FOUND


@pytest.mark.parametrize(
    ("role", "expected"),
    [
        (ProjectRoleChoices.MEMBER, status.HTTP_403_FORBIDDEN),
        (ProjectRoleChoices.ADMIN, status.HTTP_200_OK),
        (ProjectRoleChoices.OWNER, status.HTTP_200_OK),
    ],
)
def test_update_requires_admin(api_client, role, expected):
    """Only admins and owners edit the project's fields."""
    project, user = _project_with(role)
    api_client.force_login(user)

    put = api_client.put(f"/api/v1.0/projects/{project.pk}/", UPDATE_PAYLOAD, format="json")
    patch = api_client.patch(
        f"/api/v1.0/projects/{project.pk}/", {"llm_instructions": "x"}, format="json"
    )

    assert put.status_code == expected
    assert patch.status_code == expected


def test_update_by_admin_keeps_the_owner(api_client):
    """An admin's edit does not make them the project's owner."""
    project, admin = _project_with(ProjectRoleChoices.ADMIN)
    api_client.force_login(admin)

    api_client.put(f"/api/v1.0/projects/{project.pk}/", UPDATE_PAYLOAD, format="json")

    project.refresh_from_db()
    assert project.title == "renamed"
    assert project.owner != admin


@pytest.mark.parametrize(
    ("role", "expected"),
    [
        (ProjectRoleChoices.MEMBER, status.HTTP_403_FORBIDDEN),
        (ProjectRoleChoices.ADMIN, status.HTTP_403_FORBIDDEN),
        (ProjectRoleChoices.OWNER, status.HTTP_204_NO_CONTENT),
    ],
)
def test_delete_requires_owner(api_client, role, expected):
    """Only owners delete the project."""
    project, user = _project_with(role)
    api_client.force_login(user)

    response = api_client.delete(f"/api/v1.0/projects/{project.pk}/")

    assert response.status_code == expected
    assert ChatProject.objects.filter(pk=project.pk).exists() is (
        expected != status.HTTP_204_NO_CONTENT
    )


def test_create_gives_the_creator_an_owner_access(api_client):
    """Creating a project makes its creator its owner."""
    user = UserFactory()
    api_client.force_login(user)

    response = api_client.post("/api/v1.0/projects/", UPDATE_PAYLOAD, format="json")

    assert response.status_code == status.HTTP_201_CREATED
    assert response.json()["user_role"] == "owner"
    assert response.json()["accesses_count"] == 1
    assert ChatProject.objects.get().owner == user
    assert list(ChatProjectAccess.objects.values_list("project", "user", "role")) == [
        (ChatProject.objects.get().pk, user.pk, ProjectRoleChoices.OWNER)
    ]


@pytest.mark.parametrize("role", list(ProjectRoleChoices))
def test_create_conversation_in_project_with_any_role(api_client, role):
    """Any role can start a conversation in the project."""
    project, user = _project_with(role)
    api_client.force_login(user)

    response = api_client.post("/api/v1.0/chats/", {"project": str(project.pk)}, format="json")

    assert response.status_code == status.HTTP_201_CREATED
    assert response.json()["project"] == str(project.pk)


def test_create_conversation_in_project_without_access_is_refused(api_client):
    """A user cannot attach a conversation to a project they have no access to."""
    project = ChatProjectFactory()
    api_client.force_login(UserFactory())

    response = api_client.post("/api/v1.0/chats/", {"project": str(project.pk)}, format="json")

    assert response.status_code == status.HTTP_400_BAD_REQUEST


@pytest.mark.parametrize("method", ["put", "patch"])
def test_update_nests_only_the_callers_conversations(api_client, method):
    """The response of an edit does not list another member's conversations either."""
    project, member = _project_with(ProjectRoleChoices.MEMBER)
    ChatConversationFactory(project=project, owner=member)
    own = ChatConversationFactory(project=project, owner=project.owner)
    api_client.force_login(project.owner)

    response = getattr(api_client, method)(
        f"/api/v1.0/projects/{project.pk}/", UPDATE_PAYLOAD, format="json"
    )

    assert response.status_code == status.HTTP_200_OK
    assert [c["id"] for c in response.json()["conversations"]] == [str(own.pk)]


def test_member_without_the_sharing_flag_uses_the_project(api_client, feature_flags):
    """The flag is checked on the inviter: an unflagged member lists, opens and chats in it."""
    feature_flags.project_sharing = FeatureToggle.DISABLED
    project, member = _project_with(ProjectRoleChoices.MEMBER)
    api_client.force_login(member)

    listed = api_client.get("/api/v1.0/projects/")
    opened = api_client.get(f"/api/v1.0/projects/{project.pk}/")
    chat = api_client.post("/api/v1.0/chats/", {"project": str(project.pk)}, format="json")

    assert [p["id"] for p in listed.json()["results"]] == [str(project.pk)]
    assert opened.status_code == status.HTTP_200_OK
    assert chat.status_code == status.HTTP_201_CREATED
    assert chat.json()["project"] == str(project.pk)
