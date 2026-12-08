"""Tests for project accesses, roles and abilities."""

from django.core.exceptions import ValidationError

import pytest

from core.factories import UserFactory

from chat.factories import ChatProjectAccessFactory, ChatProjectFactory
from chat.models import ChatProject, ProjectRoleChoices

pytestmark = pytest.mark.django_db

NO_ACCESS_ABILITIES = {
    "retrieve": False,
    "chat": False,
    "update": False,
    "partial_update": False,
    "destroy": False,
    "attachments_list": False,
    "attachments_manage": False,
    "accesses_view": False,
    "accesses_manage": False,
    "leave": False,
}
MEMBER_ABILITIES = {
    **NO_ACCESS_ABILITIES,
    "retrieve": True,
    "chat": True,
    "attachments_list": True,
    "leave": True,
}
ADMIN_ABILITIES = {
    **MEMBER_ABILITIES,
    "update": True,
    "partial_update": True,
    "attachments_manage": True,
    "accesses_view": True,
    "accesses_manage": True,
}
OWNER_ABILITIES = {**ADMIN_ABILITIES, "destroy": True}
NO_ACCESS_ABILITIES_ON_ACCESS = {
    "destroy": False,
    "update": False,
    "partial_update": False,
    "set_role_to": [],
}


def test_role_priority():
    """Roles are ordered member < admin < owner."""
    assert ProjectRoleChoices.max("member", "owner", "admin") == "owner"
    assert ProjectRoleChoices.max("member", "admin") == "admin"


def test_access_unique_per_user_and_project():
    """A user has at most one access per project."""
    access = ChatProjectAccessFactory()

    with pytest.raises(ValidationError, match="already exists"):
        ChatProjectAccessFactory(project=access.project, user=access.user)


def test_factory_gives_owner_an_owner_access():
    """The project factory mirrors project creation: its owner gets an owner access."""
    project = ChatProjectFactory()

    assert list(project.accesses.values_list("user", "role")) == [
        (project.owner.pk, ProjectRoleChoices.OWNER)
    ]


@pytest.mark.parametrize(
    ("role", "expected"),
    [
        (None, NO_ACCESS_ABILITIES),
        (ProjectRoleChoices.MEMBER, MEMBER_ABILITIES),
        (ProjectRoleChoices.ADMIN, ADMIN_ABILITIES),
        (ProjectRoleChoices.OWNER, OWNER_ABILITIES),
    ],
)
def test_get_abilities(role, expected):
    """Abilities follow the role matrix of the sharing spec."""
    project = ChatProjectFactory()
    user = UserFactory()
    ChatProjectAccessFactory(project=project, role=ProjectRoleChoices.OWNER)  # not the last owner
    if role:
        ChatProjectAccessFactory(project=project, user=user, role=role)

    assert project.get_role(user) == role
    assert project.get_abilities(user) == expected


def test_last_owner_cannot_leave():
    """The last owner has every owner ability except leaving."""
    project = ChatProjectFactory()

    assert project.get_abilities(project.owner) == {**OWNER_ABILITIES, "leave": False}


@pytest.mark.parametrize(
    ("caller_role", "target_role", "expected"),
    [
        (None, ProjectRoleChoices.MEMBER, NO_ACCESS_ABILITIES_ON_ACCESS),
        (ProjectRoleChoices.MEMBER, ProjectRoleChoices.MEMBER, NO_ACCESS_ABILITIES_ON_ACCESS),
        (
            ProjectRoleChoices.ADMIN,
            ProjectRoleChoices.MEMBER,
            {"destroy": True, "update": True, "partial_update": True, "set_role_to": ["admin"]},
        ),
        (
            ProjectRoleChoices.ADMIN,
            ProjectRoleChoices.ADMIN,
            {"destroy": True, "update": True, "partial_update": True, "set_role_to": ["member"]},
        ),
        (ProjectRoleChoices.ADMIN, ProjectRoleChoices.OWNER, NO_ACCESS_ABILITIES_ON_ACCESS),
        (
            ProjectRoleChoices.OWNER,
            ProjectRoleChoices.MEMBER,
            {
                "destroy": True,
                "update": True,
                "partial_update": True,
                "set_role_to": ["admin", "owner"],
            },
        ),
        (
            ProjectRoleChoices.OWNER,
            ProjectRoleChoices.OWNER,
            {
                "destroy": True,
                "update": True,
                "partial_update": True,
                "set_role_to": ["member", "admin"],
            },
        ),
    ],
)
def test_access_get_abilities(caller_role, target_role, expected):
    """Admins manage members and admins, owners manage everyone, members no one."""
    project = ChatProjectFactory()  # its owner keeps the project from losing its last owner
    caller = UserFactory()
    if caller_role:
        ChatProjectAccessFactory(project=project, user=caller, role=caller_role)
    access = ChatProjectAccessFactory(project=project, role=target_role)

    assert access.get_abilities(caller) == expected


def test_access_get_abilities_last_owner():
    """Nobody can remove or demote the last owner, not even themselves."""
    project = ChatProjectFactory()
    access = project.accesses.get()

    assert access.get_abilities(project.owner) == NO_ACCESS_ABILITIES_ON_ACCESS


def test_for_user_returns_only_projects_with_an_access():
    """for_user lists the projects the user has an access to, whatever the role."""
    user = UserFactory()
    owned = ChatProjectFactory(owner=user)
    shared = ChatProjectFactory()
    ChatProjectAccessFactory(project=shared, user=user, role=ProjectRoleChoices.MEMBER)
    ChatProjectFactory()  # someone else's project

    projects = ChatProject.objects.for_user(user).order_by("created_at")

    assert [(p.pk, p.user_role, p.accesses_count, p.owners_count) for p in projects] == [
        (owned.pk, ProjectRoleChoices.OWNER, 1, 1),
        (shared.pk, ProjectRoleChoices.MEMBER, 2, 1),
    ]


def test_get_role_uses_the_annotation(django_assert_num_queries):
    """A project loaded with for_user answers get_role without a query."""
    user = UserFactory()
    ChatProjectFactory(owner=user)
    project = ChatProject.objects.for_user(user).get()

    with django_assert_num_queries(0):
        assert project.get_role(user) == ProjectRoleChoices.OWNER
        assert project.get_abilities(user)["leave"] is False
