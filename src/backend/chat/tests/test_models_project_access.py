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
}
MEMBER_ABILITIES = {
    **NO_ACCESS_ABILITIES,
    "retrieve": True,
    "chat": True,
    "attachments_list": True,
}
ADMIN_ABILITIES = {
    **MEMBER_ABILITIES,
    "update": True,
    "partial_update": True,
    "attachments_manage": True,
    "accesses_view": True,
}
OWNER_ABILITIES = {**ADMIN_ABILITIES, "destroy": True}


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
    if role:
        ChatProjectAccessFactory(project=project, user=user, role=role)

    assert project.get_role(user) == role
    assert project.get_abilities(user) == expected


def test_for_user_returns_only_projects_with_an_access():
    """for_user lists the projects the user has an access to, whatever the role."""
    user = UserFactory()
    owned = ChatProjectFactory(owner=user)
    shared = ChatProjectFactory()
    ChatProjectAccessFactory(project=shared, user=user, role=ProjectRoleChoices.MEMBER)
    ChatProjectFactory()  # someone else's project

    projects = ChatProject.objects.for_user(user).order_by("created_at")

    assert [(p.pk, p.user_role, p.accesses_count) for p in projects] == [
        (owned.pk, ProjectRoleChoices.OWNER, 1),
        (shared.pk, ProjectRoleChoices.MEMBER, 2),
    ]


def test_get_role_uses_the_annotation(django_assert_num_queries):
    """A project loaded with for_user answers get_role without a query."""
    user = UserFactory()
    ChatProjectFactory(owner=user)
    project = ChatProject.objects.for_user(user).get()

    with django_assert_num_queries(0):
        assert project.get_role(user) == ProjectRoleChoices.OWNER
