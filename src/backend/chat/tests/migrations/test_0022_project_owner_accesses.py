"""The data migration gives every existing project's owner an owner access."""

from importlib import import_module

from django.apps import apps

import pytest

from chat.factories import ChatProjectFactory
from chat.models import ChatProjectAccess, ProjectRoleChoices

pytestmark = pytest.mark.django_db

migration = import_module("chat.migrations.0022_project_owner_accesses")


def test_create_owner_accesses():
    """Each project without access gets one owner access for its owner."""
    projects = ChatProjectFactory.create_batch(2, owner_access=False)

    migration.create_owner_accesses(apps, None)

    assert sorted(ChatProjectAccess.objects.values_list("project", "user", "role")) == sorted(
        (project.pk, project.owner.pk, ProjectRoleChoices.OWNER) for project in projects
    )
