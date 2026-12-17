"""Unit tests for the ChatProjectFactory."""

import pytest

from chat.factories import ChatProjectFactory

pytestmark = pytest.mark.django_db


def test_project_factory():
    """Test that the factory creates a valid project with default values."""
    project = ChatProjectFactory()

    assert project.title.startswith("title ")
    assert project.icon
    assert project.color
    assert project.owner is not None
    assert project.conversations.count() == 0


def test_project_factory_number_of_conversations():
    """Test that number_of_conversations creates attached conversations."""
    project = ChatProjectFactory(number_of_conversations=3)

    assert project.conversations.count() == 3
    assert all(c.owner == project.owner for c in project.conversations.all())


def test_project_factory_owner_access():
    """The creator gets an owner access, unless opted out or there is no creator."""
    project = ChatProjectFactory()
    without_access = ChatProjectFactory(owner_access=False)
    without_creator = ChatProjectFactory(owner=None)

    assert list(project.accesses.values_list("user", "role")) == [(project.owner.pk, "owner")]
    assert without_access.accesses.exists() is False
    assert without_creator.accesses.exists() is False
