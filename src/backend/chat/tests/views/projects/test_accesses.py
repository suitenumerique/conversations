"""Read-only list of a project's accesses, for admins and owners."""

import pytest
from rest_framework import status

from core.factories import UserFactory
from core.feature_flags.flags import FeatureToggle

from chat.factories import ChatProjectAccessFactory, ChatProjectFactory
from chat.models import ProjectRoleChoices

pytestmark = pytest.mark.django_db


@pytest.fixture(name="sharing_enabled")
def fixture_sharing_enabled(feature_flags):
    """Turn the project sharing flag on for everyone."""
    feature_flags.project_sharing = FeatureToggle.ENABLED
    return feature_flags


def _url(project):
    return f"/api/v1.0/projects/{project.pk}/accesses/"


@pytest.mark.usefixtures("sharing_enabled")
@pytest.mark.parametrize(
    ("role", "expected"),
    [
        (ProjectRoleChoices.MEMBER, status.HTTP_403_FORBIDDEN),
        (ProjectRoleChoices.ADMIN, status.HTTP_200_OK),
        (ProjectRoleChoices.OWNER, status.HTTP_200_OK),
    ],
)
def test_list_requires_admin(api_client, role, expected):
    """Members only get the access count, not the list."""
    project = ChatProjectFactory()
    user = UserFactory()
    ChatProjectAccessFactory(project=project, user=user, role=role)
    api_client.force_login(user)

    response = api_client.get(_url(project))

    assert response.status_code == expected


@pytest.mark.usefixtures("sharing_enabled")
def test_list_without_access_is_not_found(api_client):
    """A non-member cannot see who has access."""
    project = ChatProjectFactory()
    api_client.force_login(UserFactory())

    response = api_client.get(_url(project))

    assert response.status_code == status.HTTP_404_NOT_FOUND


@pytest.mark.usefixtures("sharing_enabled")
def test_list_content(api_client):
    """Each access shows the user's id, name, email and role."""
    owner = UserFactory(full_name="Ada Owner", email="ada@example.com")
    project = ChatProjectFactory(owner=owner)
    member = UserFactory(full_name="Bob Member", email="bob@example.com")
    member_access = ChatProjectAccessFactory(project=project, user=member)
    ChatProjectAccessFactory()  # an access to another project
    api_client.force_login(owner)

    response = api_client.get(_url(project))

    owner_access = project.accesses.get(user=owner)
    assert response.json()["count"] == 2
    assert response.json()["results"] == [
        {
            "id": str(owner_access.pk),
            "user": {"id": str(owner.pk), "full_name": "Ada Owner", "email": "ada@example.com"},
            "role": "owner",
        },
        {
            "id": str(member_access.pk),
            "user": {"id": str(member.pk), "full_name": "Bob Member", "email": "bob@example.com"},
            "role": "member",
        },
    ]


def test_list_with_sharing_disabled_is_forbidden(api_client, feature_flags):
    """The access list is part of sharing, so it follows the caller's flag."""
    feature_flags.project_sharing = FeatureToggle.DISABLED
    project = ChatProjectFactory()
    api_client.force_login(project.owner)

    response = api_client.get(_url(project))

    assert response.status_code == status.HTTP_403_FORBIDDEN


@pytest.mark.usefixtures("sharing_enabled")
def test_list_is_read_only(api_client):
    """Access management comes later: no write method on this endpoint yet."""
    project = ChatProjectFactory()
    api_client.force_login(project.owner)

    response = api_client.post(
        _url(project), {"user": str(UserFactory().pk), "role": "member"}, format="json"
    )

    assert response.status_code == status.HTTP_405_METHOD_NOT_ALLOWED
