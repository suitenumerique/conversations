"""Accesses of a project: list, add, change and remove, by admins and owners."""

from unittest import mock

from django.http import Http404

import pytest
from freezegun import freeze_time
from rest_framework import status

from core.factories import UserFactory
from core.feature_flags.flags import FeatureToggle
from core.models import MaintenanceMode

from chat.factories import (
    ChatConversationFactory,
    ChatProjectAccessFactory,
    ChatProjectFactory,
)
from chat.models import ChatConversation, ChatProjectAccess, ProjectRoleChoices
from chat.services.project_accesses import (
    LastOwnerError,
    NotAllowedError,
    add_access,
    change_role,
    revoke_access,
)
from chat.tests.utils import throttle_rates

pytestmark = pytest.mark.django_db


@pytest.fixture(name="sharing_enabled")
def fixture_sharing_enabled(feature_flags):
    """Turn the project sharing flag on for everyone."""
    feature_flags.project_sharing = FeatureToggle.ENABLED
    return feature_flags


def _url(project):
    return f"/api/v1.0/projects/{project.pk}/accesses/"


def _detail_url(access):
    return f"/api/v1.0/projects/{access.project_id}/accesses/{access.pk}/"


def _project_with(role):
    """Return a project, and a user holding `role` on it (the creator when owner)."""
    project = ChatProjectFactory()
    if role == ProjectRoleChoices.OWNER:
        return project, project.owner
    user = UserFactory()
    ChatProjectAccessFactory(project=project, user=user, role=role)
    return project, user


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
            "abilities": {
                "destroy": False,
                "update": False,
                "partial_update": False,
                "set_role_to": [],
            },
        },
        {
            "id": str(member_access.pk),
            "user": {"id": str(member.pk), "full_name": "Bob Member", "email": "bob@example.com"},
            "role": "member",
            "abilities": {
                "destroy": True,
                "update": True,
                "partial_update": True,
                "set_role_to": ["admin", "owner"],
            },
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
def test_list_queries_do_not_grow_with_accesses(api_client, django_assert_max_num_queries):
    """Abilities of each access reuse the caller's role, loaded once."""
    # Create the maintenance singleton first, or the first test of a run pays
    # for it in its query count (see test_list.py)
    MaintenanceMode.get_solo()
    project = ChatProjectFactory()
    ChatProjectAccessFactory.create_batch(5, project=project)
    api_client.force_login(project.owner)

    with django_assert_max_num_queries(8):
        response = api_client.get(_url(project))

    assert response.status_code == status.HTTP_200_OK
    assert response.json()["count"] == 6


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
    """Admins add members and admins, only owners add owners, members add no one."""
    project, caller = _project_with(caller_role)
    new_user = UserFactory()
    api_client.force_login(caller)

    response = api_client.post(
        _url(project), {"user": str(new_user.pk), "role": granted_role}, format="json"
    )

    assert response.status_code == expected
    roles = list(project.accesses.filter(user=new_user).values_list("role", flat=True))
    assert roles == ([granted_role] if expected == status.HTTP_201_CREATED else [])


@pytest.mark.usefixtures("sharing_enabled")
def test_create_without_role_gives_the_member_role(api_client):
    """A role left out of the request is the least one."""
    project = ChatProjectFactory()
    new_user = UserFactory()
    api_client.force_login(project.owner)

    response = api_client.post(_url(project), {"user": str(new_user.pk)}, format="json")

    assert response.status_code == status.HTTP_201_CREATED
    assert project.accesses.get(user=new_user).role == ProjectRoleChoices.MEMBER


@pytest.mark.usefixtures("sharing_enabled")
def test_create_response_and_email(api_client, mailoutbox, django_capture_on_commit_callbacks):
    """Access is granted at once and the new member gets an email naming the project."""
    owner = UserFactory(full_name="Ada Owner")
    project = ChatProjectFactory(owner=owner, title="Budget 2027")
    new_user = UserFactory(full_name="Bob", email="bob@example.com", language="en-us")
    api_client.force_login(owner)

    with django_capture_on_commit_callbacks(execute=True):
        response = api_client.post(
            _url(project), {"user": str(new_user.pk), "role": "admin"}, format="json"
        )

    assert response.status_code == status.HTTP_201_CREATED
    access = project.accesses.get(user=new_user)
    assert response.json() == {
        "id": str(access.pk),
        "user": {"id": str(new_user.pk), "full_name": "Bob", "email": "bob@example.com"},
        "role": "admin",
        "abilities": {
            "destroy": True,
            "update": True,
            "partial_update": True,
            "set_role_to": ["member", "owner"],
        },
    }
    [email] = mailoutbox
    assert email.to == ["bob@example.com"]
    assert "Ada Owner" in email.subject
    assert "Budget 2027" in email.body
    assert "Budget 2027" in email.alternatives[0][0]


@pytest.mark.usefixtures("sharing_enabled")
def test_create_email_link_without_url_app(
    api_client, settings, mailoutbox, django_capture_on_commit_callbacks
):
    """Without DJANGO_EMAIL_URL_APP, the link is the Site domain over https."""
    settings.EMAIL_URL_APP = None
    project = ChatProjectFactory()
    new_user = UserFactory()
    api_client.force_login(project.owner)

    with django_capture_on_commit_callbacks(execute=True):
        api_client.post(_url(project), {"user": str(new_user.pk), "role": "member"}, format="json")

    [email] = mailoutbox
    assert 'href="https://example.com/"' in email.alternatives[0][0]


@pytest.mark.usefixtures("sharing_enabled")
def test_create_existing_access_is_rejected(
    api_client, mailoutbox, django_capture_on_commit_callbacks
):
    """A user already in the project cannot be added twice."""
    project = ChatProjectFactory()
    access = ChatProjectAccessFactory(project=project)
    api_client.force_login(project.owner)

    with django_capture_on_commit_callbacks(execute=True):
        response = api_client.post(
            _url(project), {"user": str(access.user_id), "role": "admin"}, format="json"
        )

    assert response.status_code == status.HTTP_400_BAD_REQUEST
    assert response.json() == {"user": ["This user already has access to the project."]}
    assert mailoutbox == []


@pytest.mark.usefixtures("sharing_enabled")
def test_create_inactive_user_is_rejected(api_client):
    """Only active users can be added."""
    project = ChatProjectFactory()
    api_client.force_login(project.owner)

    response = api_client.post(
        _url(project),
        {"user": str(UserFactory(is_active=False).pk), "role": "member"},
        format="json",
    )

    assert response.status_code == status.HTTP_400_BAD_REQUEST
    assert list(response.json()) == ["user"]


@pytest.mark.usefixtures("sharing_enabled")
def test_create_past_member_cap_is_rejected(
    api_client, settings, mailoutbox, django_capture_on_commit_callbacks
):
    """Adding past PROJECT_MAX_MEMBERS fails with a clear error."""
    settings.PROJECT_MAX_MEMBERS = 2
    project = ChatProjectFactory()
    ChatProjectAccessFactory(project=project)
    api_client.force_login(project.owner)

    with django_capture_on_commit_callbacks(execute=True):
        response = api_client.post(
            _url(project), {"user": str(UserFactory().pk), "role": "member"}, format="json"
        )

    assert response.status_code == status.HTTP_400_BAD_REQUEST
    assert response.json() == {"user": ["This project already has the maximum of 2 members."]}
    assert project.accesses.count() == 2
    assert mailoutbox == []


@pytest.mark.usefixtures("sharing_enabled")
@freeze_time("2026-12-16 10:30:00")
def test_create_throttled_over_the_rate(api_client):
    """Adding people emails them: past the rate, adding is refused, in any project.

    Frozen: the requests must all fall in the same hourly window.
    """
    owner = UserFactory()
    first, second = ChatProjectFactory(owner=owner), ChatProjectFactory(owner=owner)
    api_client.force_login(owner)

    with throttle_rates(project_share_hourly="2/hour"):
        for _ in range(2):
            response = api_client.post(
                _url(first), {"user": str(UserFactory().pk), "role": "member"}, format="json"
            )
            assert response.status_code == status.HTTP_201_CREATED
        response = api_client.post(
            _url(second), {"user": str(UserFactory().pk), "role": "member"}, format="json"
        )

    assert response.status_code == status.HTTP_429_TOO_MANY_REQUESTS
    assert second.accesses.count() == 1


def test_create_with_sharing_disabled_is_forbidden(api_client, feature_flags):
    """Adding people is sharing, so it follows the caller's flag."""
    feature_flags.project_sharing = FeatureToggle.DISABLED
    project = ChatProjectFactory()
    api_client.force_login(project.owner)

    response = api_client.post(
        _url(project), {"user": str(UserFactory().pk), "role": "member"}, format="json"
    )

    assert response.status_code == status.HTTP_403_FORBIDDEN


# -- update


@pytest.mark.usefixtures("sharing_enabled")
@pytest.mark.parametrize(
    ("caller_role", "target_role", "new_role", "expected"),
    [
        (ProjectRoleChoices.MEMBER, "member", "admin", status.HTTP_403_FORBIDDEN),
        (ProjectRoleChoices.ADMIN, "member", "admin", status.HTTP_200_OK),
        (ProjectRoleChoices.ADMIN, "admin", "member", status.HTTP_200_OK),
        (ProjectRoleChoices.ADMIN, "member", "owner", status.HTTP_403_FORBIDDEN),
        (ProjectRoleChoices.ADMIN, "owner", "member", status.HTTP_403_FORBIDDEN),
        (ProjectRoleChoices.OWNER, "member", "owner", status.HTTP_200_OK),
        (ProjectRoleChoices.OWNER, "owner", "admin", status.HTTP_200_OK),
    ],
)
def test_update_by_role(api_client, caller_role, target_role, new_role, expected):
    """Admins change members and admins, owners change everyone."""
    project, caller = _project_with(caller_role)
    access = ChatProjectAccessFactory(project=project, role=target_role)
    api_client.force_login(caller)

    response = api_client.patch(_detail_url(access), {"role": new_role}, format="json")

    assert response.status_code == expected
    access.refresh_from_db()
    assert access.role == (new_role if expected == status.HTTP_200_OK else target_role)


@pytest.mark.usefixtures("sharing_enabled")
def test_update_last_owner_cannot_be_demoted(api_client):
    """The last owner keeps their role, even when they ask for it themselves."""
    project = ChatProjectFactory()
    access = project.accesses.get()
    api_client.force_login(project.owner)

    response = api_client.patch(_detail_url(access), {"role": "admin"}, format="json")

    assert response.status_code == status.HTTP_403_FORBIDDEN
    access.refresh_from_db()
    assert access.role == ProjectRoleChoices.OWNER


@pytest.mark.usefixtures("sharing_enabled")
def test_update_cannot_change_the_user(api_client):
    """Only the role of an access changes, never whose access it is."""
    project = ChatProjectFactory()
    access = ChatProjectAccessFactory(project=project)
    api_client.force_login(project.owner)

    response = api_client.patch(
        _detail_url(access), {"user": str(UserFactory().pk), "role": "admin"}, format="json"
    )

    assert response.status_code == status.HTTP_200_OK
    user_id = access.user_id
    access.refresh_from_db()
    assert (access.user_id, access.role) == (user_id, ProjectRoleChoices.ADMIN)


@pytest.mark.usefixtures("sharing_enabled")
def test_update_access_of_another_project_is_not_found(api_client):
    """An access is only reachable under its own project."""
    project = ChatProjectFactory()
    other_access = ChatProjectAccessFactory()
    api_client.force_login(project.owner)

    response = api_client.patch(
        f"/api/v1.0/projects/{project.pk}/accesses/{other_access.pk}/",
        {"role": "admin"},
        format="json",
    )

    assert response.status_code == status.HTTP_404_NOT_FOUND


# -- destroy


@pytest.mark.usefixtures("sharing_enabled")
@pytest.mark.parametrize(
    ("caller_role", "target_role", "expected"),
    [
        (ProjectRoleChoices.MEMBER, "member", status.HTTP_403_FORBIDDEN),
        (ProjectRoleChoices.ADMIN, "member", status.HTTP_204_NO_CONTENT),
        (ProjectRoleChoices.ADMIN, "admin", status.HTTP_204_NO_CONTENT),
        (ProjectRoleChoices.ADMIN, "owner", status.HTTP_403_FORBIDDEN),
        (ProjectRoleChoices.OWNER, "owner", status.HTTP_204_NO_CONTENT),
    ],
)
def test_destroy_by_role(api_client, caller_role, target_role, expected):
    """Admins remove members and admins, owners remove everyone."""
    project, caller = _project_with(caller_role)
    access = ChatProjectAccessFactory(project=project, role=target_role)
    api_client.force_login(caller)

    response = api_client.delete(_detail_url(access))

    assert response.status_code == expected
    assert ChatProjectAccess.objects.filter(pk=access.pk).exists() is (
        expected != status.HTTP_204_NO_CONTENT
    )


@pytest.mark.usefixtures("sharing_enabled")
def test_destroy_last_owner_is_forbidden(api_client):
    """The project always keeps an owner."""
    project = ChatProjectFactory()
    access = project.accesses.get()
    api_client.force_login(project.owner)

    response = api_client.delete(_detail_url(access))

    assert response.status_code == status.HTTP_403_FORBIDDEN
    assert ChatProjectAccess.objects.filter(pk=access.pk).exists()


@pytest.mark.usefixtures("sharing_enabled")
def test_destroy_moves_the_removed_user_conversations_out(
    api_client, mailoutbox, django_capture_on_commit_callbacks
):
    """The removed user's conversations go to "Your chats"; nobody else's move, no email."""
    project = ChatProjectFactory()
    access = ChatProjectAccessFactory(project=project)
    removed_conversation = ChatConversationFactory(owner=access.user, project=project)
    owner_conversation = ChatConversationFactory(owner=project.owner, project=project)
    api_client.force_login(project.owner)

    with django_capture_on_commit_callbacks(execute=True):
        response = api_client.delete(_detail_url(access))

    assert response.status_code == status.HTTP_204_NO_CONTENT
    assert ChatConversation.objects.get(pk=removed_conversation.pk).project_id is None
    assert ChatConversation.objects.get(pk=owner_conversation.pk).project_id == project.pk
    assert mailoutbox == []


@pytest.mark.usefixtures("sharing_enabled")
def test_create_succeeds_when_the_email_cannot_be_queued(
    api_client, django_capture_on_commit_callbacks
):
    """A broker failure after commit does not turn the created access into an error."""
    project = ChatProjectFactory()
    new_user = UserFactory()
    api_client.force_login(project.owner)

    with (
        mock.patch(
            "chat.services.project_accesses.send_project_access_email_task.delay",
            side_effect=ConnectionError,
        ) as delay,
        django_capture_on_commit_callbacks(execute=True),
    ):
        response = api_client.post(
            _url(project), {"user": str(new_user.pk), "role": "member"}, format="json"
        )

    assert response.status_code == status.HTTP_201_CREATED
    delay.assert_called_once()
    assert project.accesses.filter(user=new_user).exists()


def test_revoke_checks_the_current_role_not_the_one_read_earlier():
    """An access read as member but promoted meanwhile is still the last owner's guard."""
    project = ChatProjectFactory()
    access = ChatProjectAccessFactory(project=project, role=ProjectRoleChoices.MEMBER)
    ChatProjectAccess.objects.filter(pk=access.pk).update(role=ProjectRoleChoices.OWNER)
    project.accesses.filter(user=project.owner).delete()

    with pytest.raises(LastOwnerError):
        revoke_access(access)

    assert ChatProjectAccess.objects.filter(pk=access.pk).exists()


def test_change_role_of_a_removed_access_is_not_found():
    """An access removed meanwhile is reported missing, not recreated."""
    access = ChatProjectAccessFactory(role=ProjectRoleChoices.MEMBER)
    ChatProjectAccess.objects.filter(pk=access.pk).delete()

    with pytest.raises(Http404):
        change_role(access, ProjectRoleChoices.ADMIN)

    assert not ChatProjectAccess.objects.filter(pk=access.pk).exists()


def test_change_role_rechecks_the_target_role_under_the_lock():
    """An admin cannot demote an access promoted to owner since the view read it."""
    project = ChatProjectFactory()
    admin = ChatProjectAccessFactory(project=project, role=ProjectRoleChoices.ADMIN)
    access = ChatProjectAccessFactory(project=project, role=ProjectRoleChoices.ADMIN)
    ChatProjectAccess.objects.filter(pk=access.pk).update(role=ProjectRoleChoices.OWNER)

    with pytest.raises(NotAllowedError):
        change_role(access, ProjectRoleChoices.MEMBER, caller=admin.user)

    assert ChatProjectAccess.objects.get(pk=access.pk).role == ProjectRoleChoices.OWNER


def test_revoke_rechecks_the_caller_role_under_the_lock():
    """A caller demoted to member since the view checked them cannot remove anyone."""
    project = ChatProjectFactory()
    admin = ChatProjectAccessFactory(project=project, role=ProjectRoleChoices.ADMIN)
    access = ChatProjectAccessFactory(project=project, role=ProjectRoleChoices.MEMBER)
    project = type(project).objects.for_user(admin.user).get(pk=project.pk)
    access.project = project  # as the view loads it, with the caller's role annotated
    ChatProjectAccess.objects.filter(pk=admin.pk).update(role=ProjectRoleChoices.MEMBER)

    with pytest.raises(NotAllowedError):
        revoke_access(access, caller=admin.user)

    assert ChatProjectAccess.objects.filter(pk=access.pk).exists()


@pytest.mark.usefixtures("sharing_enabled")
def test_create_without_role_adds_a_member(api_client):
    """The role defaults to member when omitted."""
    project, admin = _project_with(ProjectRoleChoices.ADMIN)
    new_user = UserFactory()
    api_client.force_login(admin)

    response = api_client.post(_url(project), {"user": str(new_user.pk)}, format="json")

    assert response.status_code == status.HTTP_201_CREATED
    assert project.accesses.get(user=new_user).role == ProjectRoleChoices.MEMBER


def test_add_access_rechecks_the_issuer_role_under_the_lock():
    """An owner demoted to admin since the view checked them cannot add an owner."""
    project = ChatProjectFactory()
    ChatProjectAccessFactory(project=project, role=ProjectRoleChoices.OWNER)
    project.accesses.filter(user=project.owner).update(role=ProjectRoleChoices.ADMIN)
    new_user = UserFactory()

    with pytest.raises(NotAllowedError):
        add_access(project, new_user, ProjectRoleChoices.OWNER, issuer=project.owner)

    assert not project.accesses.filter(user=new_user).exists()


def test_add_access_by_a_removed_issuer_is_refused():
    """An admin removed since the view checked them cannot add anyone."""
    project, admin = _project_with(ProjectRoleChoices.ADMIN)
    project.accesses.filter(user=admin).delete()
    new_user = UserFactory()

    with pytest.raises(NotAllowedError):
        add_access(project, new_user, ProjectRoleChoices.MEMBER, issuer=admin)

    assert not project.accesses.filter(user=new_user).exists()
