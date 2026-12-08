"""Leaving a project."""

import pytest
from rest_framework import status

from core.factories import UserFactory
from core.feature_flags.flags import FeatureToggle

from chat.factories import (
    ChatConversationFactory,
    ChatProjectAccessFactory,
    ChatProjectFactory,
)
from chat.models import ChatConversation, ProjectRoleChoices

pytestmark = pytest.mark.django_db


def _url(project):
    return f"/api/v1.0/projects/{project.pk}/leave/"


@pytest.mark.parametrize("role", [ProjectRoleChoices.MEMBER, ProjectRoleChoices.ADMIN])
def test_leave(api_client, role):
    """A member or admin leaves; their conversations go to "Your chats", others' stay."""
    project = ChatProjectFactory()
    user = UserFactory()
    ChatProjectAccessFactory(project=project, user=user, role=role)
    own_conversation = ChatConversationFactory(owner=user, project=project)
    owner_conversation = ChatConversationFactory(owner=project.owner, project=project)
    api_client.force_login(user)

    response = api_client.post(_url(project))

    assert response.status_code == status.HTTP_204_NO_CONTENT
    assert not project.accesses.filter(user=user).exists()
    assert ChatConversation.objects.get(pk=own_conversation.pk).project_id is None
    assert ChatConversation.objects.get(pk=owner_conversation.pk).project_id == project.pk


def test_leave_owner_with_another_owner(api_client):
    """An owner can leave while another owner remains."""
    project = ChatProjectFactory()
    ChatProjectAccessFactory(project=project, role=ProjectRoleChoices.OWNER)
    api_client.force_login(project.owner)

    response = api_client.post(_url(project))

    assert response.status_code == status.HTTP_204_NO_CONTENT
    assert not project.accesses.filter(user=project.owner).exists()


def test_leave_last_owner_is_forbidden(api_client):
    """The last owner cannot leave, even with other members."""
    project = ChatProjectFactory()
    ChatProjectAccessFactory(project=project, role=ProjectRoleChoices.ADMIN)
    api_client.force_login(project.owner)

    response = api_client.post(_url(project))

    assert response.status_code == status.HTTP_403_FORBIDDEN
    assert project.accesses.filter(user=project.owner).exists()


def test_leave_without_access_is_not_found(api_client):
    """Leaving a project you are not in is not found."""
    project = ChatProjectFactory()
    api_client.force_login(UserFactory())

    response = api_client.post(_url(project))

    assert response.status_code == status.HTTP_404_NOT_FOUND


def test_leave_anonymous(api_client):
    """Anonymous users cannot leave anything."""
    response = api_client.post(_url(ChatProjectFactory()))

    assert response.status_code == status.HTTP_401_UNAUTHORIZED


def test_leave_does_not_need_the_sharing_flag(api_client, feature_flags):
    """The flag is checked on the inviter, so an unflagged member can still leave."""
    feature_flags.project_sharing = FeatureToggle.DISABLED
    project = ChatProjectFactory()
    user = UserFactory()
    ChatProjectAccessFactory(project=project, user=user)
    api_client.force_login(user)

    response = api_client.post(_url(project))

    assert response.status_code == status.HTTP_204_NO_CONTENT
