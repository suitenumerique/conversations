"""Invitations to a project, for people without an account: list, create, change, cancel."""

from datetime import timedelta
from unittest import mock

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
from chat.services.project_accesses import (
    AccountExistsError,
    NotAllowedError,
    cancel_invitation,
    change_invitation_role,
    change_role,
    invite,
    revoke_access,
)
from chat.sharing_tasks import (
    purge_expired_invitations_task,
    send_project_invitation_email_task,
)
from chat.tests.utils import throttle_rates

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
def test_create_for_a_deactivated_account_is_rejected(api_client, mailoutbox):
    """A deactivated account can be neither added nor invited: say why."""
    UserFactory(email="bob@example.com", is_active=False)
    project = ChatProjectFactory()
    api_client.force_login(project.owner)

    response = api_client.post(
        _url(project), {"email": "bob@example.com", "role": "member"}, format="json"
    )

    assert response.status_code == status.HTTP_400_BAD_REQUEST
    assert response.json() == {"email": ["This account is deactivated."]}
    assert project.invitations.exists() is False
    assert mailoutbox == []


@pytest.mark.usefixtures("sharing_enabled")
def test_create_replaces_an_expired_invitation(
    api_client, settings, mailoutbox, django_capture_on_commit_callbacks
):
    """An email whose invitation expired is invited again, and emailed again."""
    settings.PROJECT_INVITATION_VALIDITY_DURATION = 3600
    project = ChatProjectFactory()
    with freeze_time(timezone.now() - timedelta(hours=2)):
        expired = ChatProjectInvitationFactory(
            project=project, email="bob@example.com", role=ProjectRoleChoices.ADMIN
        )
    api_client.force_login(project.owner)

    with django_capture_on_commit_callbacks(execute=True):
        response = api_client.post(
            _url(project), {"email": "bob@example.com", "role": "member"}, format="json"
        )

    assert response.status_code == status.HTTP_201_CREATED
    [invitation] = project.invitations.all()
    assert invitation.pk != expired.pk
    assert (invitation.email, invitation.role) == ("bob@example.com", ProjectRoleChoices.MEMBER)
    assert invitation.is_expired is False
    assert [message.to for message in mailoutbox] == [["bob@example.com"]]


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


@pytest.mark.usefixtures("sharing_enabled")
@freeze_time("2026-12-16 10:30:00")
def test_create_shares_the_rate_of_adding_people(api_client):
    """Inviting and adding both email someone: they count against the same rate.

    Cancelling and inviting again counts too, so it cannot resend emails forever.
    Frozen: the requests must all fall in the same hourly window.
    """
    project = ChatProjectFactory()
    api_client.force_login(project.owner)
    added = api_client.post(
        f"/api/v1.0/projects/{project.pk}/accesses/",
        {"user": str(UserFactory().pk), "role": "member"},
        format="json",
    )
    invited = api_client.post(_url(project), {"email": "ada@example.com", "role": "member"})
    assert (added.status_code, invited.status_code) == (201, 201)

    with throttle_rates(project_share_hourly="2/hour"):
        api_client.delete(f"{_url(project)}{invited.json()['id']}/")
        response = api_client.post(_url(project), {"email": "ada@example.com", "role": "member"})

    assert response.status_code == status.HTTP_429_TOO_MANY_REQUESTS
    assert not project.invitations.exists()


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


# -- races and failures


@pytest.mark.usefixtures("sharing_enabled")
def test_create_succeeds_when_the_email_cannot_be_queued(
    api_client, django_capture_on_commit_callbacks
):
    """A broker failure after commit does not turn the created invitation into an error."""
    project = ChatProjectFactory()
    api_client.force_login(project.owner)

    with (
        mock.patch(
            "chat.services.project_accesses.send_project_invitation_email_task.delay",
            side_effect=ConnectionError,
        ) as delay,
        django_capture_on_commit_callbacks(execute=True),
    ):
        response = api_client.post(
            _url(project), {"email": "new@example.com", "role": "member"}, format="json"
        )

    assert response.status_code == status.HTTP_201_CREATED
    delay.assert_called_once()
    assert project.invitations.filter(email="new@example.com").exists()


def test_invite_an_email_whose_account_was_just_created():
    """An account created since the email was checked is refused, not left pending."""
    project = ChatProjectFactory()
    UserFactory(email="bob@example.com")

    with pytest.raises(AccountExistsError):
        invite(project, "bob@example.com", ProjectRoleChoices.MEMBER, issuer=project.owner)

    assert project.invitations.exists() is False


def test_change_invitation_role_rechecks_its_role_under_the_lock():
    """An admin cannot change an invitation turned into an owner one since it was read."""
    project, admin = _project_with(ProjectRoleChoices.ADMIN)
    invitation = ChatProjectInvitationFactory(project=project, role=ProjectRoleChoices.MEMBER)
    ChatProjectInvitation.objects.filter(pk=invitation.pk).update(role=ProjectRoleChoices.OWNER)

    with pytest.raises(NotAllowedError):
        change_invitation_role(invitation, ProjectRoleChoices.ADMIN, caller=admin)

    assert ChatProjectInvitation.objects.get(pk=invitation.pk).role == ProjectRoleChoices.OWNER


def test_cancel_invitation_rechecks_the_caller_role_under_the_lock():
    """A caller demoted to member since the view checked them cannot cancel."""
    project, admin = _project_with(ProjectRoleChoices.ADMIN)
    invitation = ChatProjectInvitationFactory(project=project, role=ProjectRoleChoices.MEMBER)
    invitation.project = type(project).objects.for_user(admin).get(pk=project.pk)
    project.accesses.filter(user=admin).update(role=ProjectRoleChoices.MEMBER)

    with pytest.raises(NotAllowedError):
        cancel_invitation(invitation, caller=admin)

    assert ChatProjectInvitation.objects.filter(pk=invitation.pk).exists()


def test_email_task_skips_an_expired_invitation(settings, mailoutbox):
    """An invitation expired before its email went out is not emailed."""
    settings.PROJECT_INVITATION_VALIDITY_DURATION = 3600
    with freeze_time(timezone.now() - timedelta(hours=2)):
        invitation = ChatProjectInvitationFactory()

    send_project_invitation_email_task(str(invitation.pk), str(invitation.issuer_id))

    assert mailoutbox == []


@pytest.mark.usefixtures("sharing_enabled")
def test_create_without_role_invites_a_member(api_client):
    """The role defaults to member when omitted."""
    project, admin = _project_with(ProjectRoleChoices.ADMIN)
    api_client.force_login(admin)

    response = api_client.post(_url(project), {"email": "new@example.com"}, format="json")

    assert response.status_code == status.HTTP_201_CREATED
    assert project.invitations.get(email="new@example.com").role == ProjectRoleChoices.MEMBER


def test_invite_rechecks_the_issuer_role_under_the_lock():
    """An owner demoted to admin since the view checked them cannot invite an owner."""
    project = ChatProjectFactory()
    ChatProjectAccessFactory(project=project, role=ProjectRoleChoices.OWNER)
    project.accesses.filter(user=project.owner).update(role=ProjectRoleChoices.ADMIN)

    with pytest.raises(NotAllowedError):
        invite(project, "bob@example.com", ProjectRoleChoices.OWNER, issuer=project.owner)

    assert project.invitations.exists() is False


@freeze_time("2026-12-22T10:00:00Z")
def test_invitation_email_says_which_address_to_use_and_until_when(settings, mailoutbox):
    """Only an account with this exact email, created in time, accepts the invitation."""
    settings.PROJECT_INVITATION_VALIDITY_DURATION = 7 * 24 * 3600
    invitation = ChatProjectInvitationFactory(email="bob@example.com")

    send_project_invitation_email_task(str(invitation.pk), str(invitation.issuer_id))

    [email] = mailoutbox
    expected = "Sign in with bob@example.com before Dec. 29, 2026 to join the project."
    assert expected in " ".join(email.body.split())
    [(html, _mimetype)] = email.alternatives
    assert expected in html


def test_revoke_cancels_the_invitations_they_sent():
    """A removed owner cannot come back through an invitation to another of their addresses."""
    project = ChatProjectFactory()
    removed = ChatProjectAccessFactory(project=project, role=ProjectRoleChoices.OWNER)
    ChatProjectInvitationFactory(
        project=project, issuer=removed.user, role=ProjectRoleChoices.OWNER
    )
    ChatProjectInvitationFactory(
        project=project, issuer=removed.user, role=ProjectRoleChoices.MEMBER
    )
    kept = ChatProjectInvitationFactory(project=project, issuer=project.owner)
    elsewhere = ChatProjectInvitationFactory(issuer=removed.user)

    revoke_access(removed, caller=project.owner)

    assert list(ChatProjectInvitation.objects.order_by("created_at")) == [kept, elsewhere]


@pytest.mark.parametrize(
    ("new_role", "kept_roles"),
    [
        (ProjectRoleChoices.ADMIN, [ProjectRoleChoices.ADMIN, ProjectRoleChoices.MEMBER]),
        (ProjectRoleChoices.MEMBER, []),
    ],
)
def test_demotion_cancels_the_invitations_they_can_no_longer_send(new_role, kept_roles):
    """A demoted owner only keeps the invitations their new role could send."""
    project = ChatProjectFactory()
    demoted = ChatProjectAccessFactory(project=project, role=ProjectRoleChoices.OWNER)
    for role in ProjectRoleChoices.values:
        ChatProjectInvitationFactory(project=project, issuer=demoted.user, role=role)

    change_role(demoted, new_role, caller=project.owner)

    assert sorted(project.invitations.values_list("role", flat=True)) == sorted(kept_roles)


def test_revoke_cancels_the_invitations_whose_role_they_changed():
    """Raising someone else's invitation to owner is granting that role: it is cancelled too."""
    project = ChatProjectFactory()
    removed = ChatProjectAccessFactory(project=project, role=ProjectRoleChoices.OWNER)
    invitation = ChatProjectInvitationFactory(
        project=project, issuer=project.owner, role=ProjectRoleChoices.MEMBER
    )
    change_invitation_role(invitation, ProjectRoleChoices.OWNER, caller=removed.user)

    revoke_access(removed, caller=project.owner)

    assert project.invitations.exists() is False


@pytest.mark.parametrize("retention_days", [30, 10])
def test_purge_deletes_invitations_expired_for_the_retention(settings, retention_days):
    """Expired invitations stay listed for a while, then their email is not kept."""
    settings.PROJECT_INVITATION_VALIDITY_DURATION = 7 * 24 * 3600
    settings.PROJECT_INVITATION_RETENTION_DAYS = retention_days
    now = timezone.now()
    with freeze_time(now - timedelta(days=7 + retention_days + 1)):
        ChatProjectInvitationFactory()
    with freeze_time(now - timedelta(days=7 + retention_days - 1)):
        recently_expired = ChatProjectInvitationFactory()
    valid = ChatProjectInvitationFactory()

    purge_expired_invitations_task()

    assert list(ChatProjectInvitation.objects.order_by("created_at")) == [recently_expired, valid]
