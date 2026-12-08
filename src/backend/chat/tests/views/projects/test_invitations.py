"""Invitations to a project, for people without an account: list, create, change, cancel."""

from datetime import timedelta

from django.utils import timezone

import pytest
from freezegun import freeze_time
from rest_framework import status

from core.factories import UserFactory
from core.feature_flags.flags import FeatureToggle

from chat.factories import (
    ChatProjectAccessFactory,
    ChatProjectFactory,
    ChatProjectInvitationFactory,
)
from chat.models import ChatProjectInvitation, ProjectRoleChoices

pytestmark = pytest.mark.django_db


@pytest.fixture(name="sharing_enabled")
def fixture_sharing_enabled(feature_flags):
    """Turn the project sharing flag on for everyone."""
    feature_flags.project_sharing = FeatureToggle.ENABLED
    return feature_flags


def _url(project):
    return f"/api/v1.0/projects/{project.pk}/invitations/"


def _detail_url(invitation):
    return f"/api/v1.0/projects/{invitation.project_id}/invitations/{invitation.pk}/"


def _project_with(role):
    """Return a project, and a user holding `role` on it (the creator when owner)."""
    project = ChatProjectFactory()
    if role == ProjectRoleChoices.OWNER:
        return project, project.owner
    user = UserFactory()
    ChatProjectAccessFactory(project=project, user=user, role=role)
    return project, user


# -- list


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
    """Members do not see pending invitations."""
    project, user = _project_with(role)
    api_client.force_login(user)

    response = api_client.get(_url(project))

    assert response.status_code == expected


@pytest.mark.usefixtures("sharing_enabled")
def test_list_without_access_is_not_found(api_client):
    """A non-member cannot see who is invited."""
    project = ChatProjectFactory()
    api_client.force_login(UserFactory())

    response = api_client.get(_url(project))

    assert response.status_code == status.HTTP_404_NOT_FOUND


def test_list_with_sharing_disabled_is_forbidden(api_client, feature_flags):
    """Invitations follow the caller's sharing flag."""
    feature_flags.project_sharing = FeatureToggle.DISABLED
    project = ChatProjectFactory()
    api_client.force_login(project.owner)

    response = api_client.get(_url(project))

    assert response.status_code == status.HTTP_403_FORBIDDEN


@pytest.mark.usefixtures("sharing_enabled")
def test_list_content(api_client, settings):
    """Each invitation shows its email, role, expiry and what the caller may do with it.

    Expired invitations stay listed, flagged, so an admin can cancel and resend them.
    """
    settings.PROJECT_INVITATION_VALIDITY_DURATION = 3600
    project = ChatProjectFactory()
    with freeze_time(timezone.now() - timedelta(hours=2)):
        expired = ChatProjectInvitationFactory(project=project, email="old@example.com")
    pending = ChatProjectInvitationFactory(project=project, email="new@example.com", role="admin")
    ChatProjectInvitationFactory()  # another project's
    api_client.force_login(project.owner)

    response = api_client.get(_url(project))

    assert response.status_code == status.HTTP_200_OK
    assert response.json()["results"] == [
        {
            "id": str(expired.pk),
            "email": "old@example.com",
            "role": "member",
            "created_at": expired.created_at.isoformat().replace("+00:00", "Z"),
            "is_expired": True,
            "abilities": {
                "destroy": True,
                "update": True,
                "partial_update": True,
                "set_role_to": ["admin", "owner"],
            },
        },
        {
            "id": str(pending.pk),
            "email": "new@example.com",
            "role": "admin",
            "created_at": pending.created_at.isoformat().replace("+00:00", "Z"),
            "is_expired": False,
            "abilities": {
                "destroy": True,
                "update": True,
                "partial_update": True,
                "set_role_to": ["member", "owner"],
            },
        },
    ]


# -- create


@pytest.mark.usefixtures("sharing_enabled")
@pytest.mark.parametrize(
    ("caller_role", "granted_role", "expected"),
    [
        (ProjectRoleChoices.MEMBER, ProjectRoleChoices.MEMBER, status.HTTP_403_FORBIDDEN),
        (ProjectRoleChoices.ADMIN, ProjectRoleChoices.MEMBER, status.HTTP_201_CREATED),
        (ProjectRoleChoices.ADMIN, ProjectRoleChoices.ADMIN, status.HTTP_201_CREATED),
        (ProjectRoleChoices.ADMIN, ProjectRoleChoices.OWNER, status.HTTP_403_FORBIDDEN),
        (ProjectRoleChoices.OWNER, ProjectRoleChoices.OWNER, status.HTTP_201_CREATED),
    ],
)
def test_create_by_role(api_client, caller_role, granted_role, expected):
    """Admins invite members and admins, only owners invite owners, members invite no one."""
    project, caller = _project_with(caller_role)
    api_client.force_login(caller)

    response = api_client.post(
        _url(project), {"email": "new@example.com", "role": granted_role}, format="json"
    )

    assert response.status_code == expected
    roles = list(project.invitations.values_list("role", flat=True))
    assert roles == ([granted_role] if expected == status.HTTP_201_CREATED else [])


@pytest.mark.usefixtures("sharing_enabled")
def test_create_response_and_email(
    api_client, settings, mailoutbox, django_capture_on_commit_callbacks
):
    """The invitation is stored with a normalized email and the invitee gets an email."""
    settings.EMAIL_URL_APP = "https://chat.example.com"
    owner = UserFactory(full_name="Ada Owner")
    project = ChatProjectFactory(owner=owner, title="Budget 2027")
    api_client.force_login(owner)

    with django_capture_on_commit_callbacks(execute=True):
        response = api_client.post(
            _url(project), {"email": " Bob@Example.com ", "role": "admin"}, format="json"
        )

    assert response.status_code == status.HTTP_201_CREATED
    invitation = project.invitations.get()
    assert (invitation.email, invitation.role, invitation.issuer) == (
        "bob@example.com",
        "admin",
        owner,
    )
    assert response.json()["id"] == str(invitation.pk)
    assert response.json()["is_expired"] is False
    [email] = mailoutbox
    assert email.to == ["bob@example.com"]
    assert "Ada Owner" in email.subject
    assert "Budget 2027" in email.body
    assert f"https://chat.example.com/projects/{project.pk}" in email.body


@pytest.mark.usefixtures("sharing_enabled")
def test_create_for_an_existing_account_is_rejected(api_client, mailoutbox):
    """Someone with an account is added directly, not invited."""
    UserFactory(email="bob@example.com")
    project = ChatProjectFactory()
    api_client.force_login(project.owner)

    response = api_client.post(
        _url(project), {"email": "BOB@example.com", "role": "member"}, format="json"
    )

    assert response.status_code == status.HTTP_400_BAD_REQUEST
    assert response.json() == {"email": ["This email already belongs to a user: add them instead."]}
    assert project.invitations.exists() is False
    assert mailoutbox == []


@pytest.mark.usefixtures("sharing_enabled")
def test_create_twice_is_rejected(api_client):
    """An email is invited to a project once."""
    project = ChatProjectFactory()
    ChatProjectInvitationFactory(project=project, email="bob@example.com")
    api_client.force_login(project.owner)

    response = api_client.post(
        _url(project), {"email": "Bob@example.com", "role": "member"}, format="json"
    )

    assert response.status_code == status.HTTP_400_BAD_REQUEST
    assert response.json() == {"email": ["This email is already invited to the project."]}


@pytest.mark.usefixtures("sharing_enabled")
def test_create_invalid_email_is_rejected(api_client):
    """Only email addresses can be invited."""
    project = ChatProjectFactory()
    api_client.force_login(project.owner)

    response = api_client.post(_url(project), {"email": "bob", "role": "member"}, format="json")

    assert response.status_code == status.HTTP_400_BAD_REQUEST
    assert list(response.json()) == ["email"]


@pytest.mark.usefixtures("sharing_enabled")
def test_create_past_member_cap_is_rejected(api_client, settings):
    """Pending invitations count toward PROJECT_MAX_MEMBERS, expired ones do not."""
    settings.PROJECT_MAX_MEMBERS = 3
    settings.PROJECT_INVITATION_VALIDITY_DURATION = 3600
    project = ChatProjectFactory()  # the owner: 1
    ChatProjectInvitationFactory(project=project)  # 2
    with freeze_time(timezone.now() - timedelta(hours=2)):
        ChatProjectInvitationFactory(project=project)  # expired, not counted
    api_client.force_login(project.owner)

    accepted = api_client.post(
        _url(project), {"email": "third@example.com", "role": "member"}, format="json"
    )
    refused = api_client.post(
        _url(project), {"email": "fourth@example.com", "role": "member"}, format="json"
    )

    assert accepted.status_code == status.HTTP_201_CREATED
    assert refused.status_code == status.HTTP_400_BAD_REQUEST
    assert refused.json() == {"email": ["This project already has the maximum of 3 members."]}


@pytest.mark.usefixtures("sharing_enabled")
def test_direct_add_counts_pending_invitations(api_client, settings):
    """Adding a user directly also counts the pending invitations."""
    settings.PROJECT_MAX_MEMBERS = 2
    project = ChatProjectFactory()
    ChatProjectInvitationFactory(project=project)
    api_client.force_login(project.owner)

    response = api_client.post(
        f"/api/v1.0/projects/{project.pk}/accesses/",
        {"user": str(UserFactory().pk), "role": "member"},
        format="json",
    )

    assert response.status_code == status.HTTP_400_BAD_REQUEST
    assert project.accesses.count() == 1


def test_create_with_sharing_disabled_is_forbidden(api_client, feature_flags):
    """Inviting is sharing, so it follows the caller's flag."""
    feature_flags.project_sharing = FeatureToggle.DISABLED
    project = ChatProjectFactory()
    api_client.force_login(project.owner)

    response = api_client.post(
        _url(project), {"email": "new@example.com", "role": "member"}, format="json"
    )

    assert response.status_code == status.HTTP_403_FORBIDDEN


# -- update


@pytest.mark.usefixtures("sharing_enabled")
@pytest.mark.parametrize(
    ("caller_role", "target_role", "new_role", "expected"),
    [
        (ProjectRoleChoices.MEMBER, "member", "admin", status.HTTP_403_FORBIDDEN),
        (ProjectRoleChoices.ADMIN, "member", "admin", status.HTTP_200_OK),
        (ProjectRoleChoices.ADMIN, "member", "owner", status.HTTP_403_FORBIDDEN),
        (ProjectRoleChoices.ADMIN, "owner", "member", status.HTTP_403_FORBIDDEN),
        (ProjectRoleChoices.OWNER, "owner", "member", status.HTTP_200_OK),
    ],
)
def test_update_by_role(api_client, caller_role, target_role, new_role, expected):
    """Admins change member and admin invitations, owners change every invitation."""
    project, caller = _project_with(caller_role)
    invitation = ChatProjectInvitationFactory(project=project, role=target_role)
    api_client.force_login(caller)

    response = api_client.patch(_detail_url(invitation), {"role": new_role}, format="json")

    assert response.status_code == expected
    invitation.refresh_from_db()
    assert invitation.role == (new_role if expected == status.HTTP_200_OK else target_role)


@pytest.mark.usefixtures("sharing_enabled")
def test_update_cannot_change_the_email(api_client):
    """Only the role of an invitation changes."""
    project = ChatProjectFactory()
    invitation = ChatProjectInvitationFactory(project=project, email="bob@example.com")
    api_client.force_login(project.owner)

    response = api_client.patch(
        _detail_url(invitation), {"email": "eve@example.com", "role": "admin"}, format="json"
    )

    assert response.status_code == status.HTTP_200_OK
    invitation.refresh_from_db()
    assert (invitation.email, invitation.role) == ("bob@example.com", "admin")


# -- destroy


@pytest.mark.usefixtures("sharing_enabled")
@pytest.mark.parametrize(
    ("caller_role", "target_role", "expected"),
    [
        (ProjectRoleChoices.MEMBER, "member", status.HTTP_403_FORBIDDEN),
        (ProjectRoleChoices.ADMIN, "admin", status.HTTP_204_NO_CONTENT),
        (ProjectRoleChoices.ADMIN, "owner", status.HTTP_403_FORBIDDEN),
        (ProjectRoleChoices.OWNER, "owner", status.HTTP_204_NO_CONTENT),
    ],
)
def test_destroy_by_role(api_client, caller_role, target_role, expected):
    """Admins cancel member and admin invitations, owners cancel every invitation."""
    project, caller = _project_with(caller_role)
    invitation = ChatProjectInvitationFactory(project=project, role=target_role)
    api_client.force_login(caller)

    response = api_client.delete(_detail_url(invitation))

    assert response.status_code == expected
    assert ChatProjectInvitation.objects.filter(pk=invitation.pk).exists() is (
        expected != status.HTTP_204_NO_CONTENT
    )


@pytest.mark.usefixtures("sharing_enabled")
def test_destroy_invitation_of_another_project_is_not_found(api_client):
    """An invitation is only reachable under its own project."""
    project = ChatProjectFactory()
    other = ChatProjectInvitationFactory()
    api_client.force_login(project.owner)

    response = api_client.delete(f"/api/v1.0/projects/{project.pk}/invitations/{other.pk}/")

    assert response.status_code == status.HTTP_404_NOT_FOUND
