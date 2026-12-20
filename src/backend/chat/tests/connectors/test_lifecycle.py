"""Retiring a connector removes its slug from every user's opt-ins."""

from io import StringIO
from unittest.mock import patch

from django.core.management import call_command

import pytest

from chat.connectors.lifecycle import connector_retired, retire_connectors
from chat.factories import UserFactory
from chat.tasks import retire_connectors_task

pytestmark = pytest.mark.django_db


def _declaration(slug, **fields):
    """A minimal declaration."""
    return {
        "slug": slug,
        "name": slug.title(),
        "url": f"https://{slug}.example/mcp",
        "tier": "partner",
        "instructions": f"Use the {slug} tools.",
        **fields,
    }


@pytest.fixture(name="old_retired", autouse=True)
def old_retired_fixture(declare_connectors):
    """`old` is retired, `open` is in use, `offline` is no longer declared."""
    declare_connectors([_declaration("old", retired=True), _declaration("open")])


def _opt_ins(*users):
    """Each user's opt-ins, as stored."""
    for user in users:
        user.refresh_from_db()
    return [user.allowed_connectors for user in users]


def test_retiring_removes_only_the_retired_slug():
    """Other opt-ins, including a connector merely offline, are kept in order."""
    both = UserFactory(allowed_connectors=["open", "old", "offline"])
    only_old = UserFactory(allowed_connectors=["old"])
    neither = UserFactory(allowed_connectors=["open"])

    assert retire_connectors() == {"old": 2}

    assert _opt_ins(both, only_old, neither) == [["open", "offline"], [], ["open"]]


def test_retiring_again_changes_nothing():
    """Safe to rerun."""
    user = UserFactory(allowed_connectors=["old", "open"])
    retire_connectors()

    assert retire_connectors() == {"old": 0}
    assert _opt_ins(user) == [["open"]]


def test_every_run_announces_each_retired_slug():
    """A receiver dropping per-user state runs again with the cleanup."""
    received = []

    def receiver(sender, slug, **kwargs):  # pylint: disable=unused-argument
        received.append(slug)

    connector_retired.connect(receiver)
    try:
        retire_connectors()
        retire_connectors()
    finally:
        connector_retired.disconnect(receiver)

    assert received == ["old", "old"]


def test_nothing_is_retired_without_a_retired_declaration(declare_connectors):
    """A connector only taken offline keeps its opt-ins."""
    declare_connectors([_declaration("open")])
    user = UserFactory(allowed_connectors=["old", "open"])

    assert not retire_connectors()
    assert _opt_ins(user) == [["old", "open"]]


def test_the_task_retires():
    """The Celery task runs the same cleanup."""
    user = UserFactory(allowed_connectors=["old"])

    retire_connectors_task()

    assert _opt_ins(user) == [[]]


def test_the_command_reports_what_it_removed():
    """One line per retired slug."""
    UserFactory(allowed_connectors=["old"])
    out = StringIO()

    call_command("retire_connectors", stdout=out)

    assert out.getvalue() == "old: removed from 1 user(s).\n"


def test_the_command_says_when_nothing_is_retired():
    """No retired declaration: nothing to do, and said so."""
    out = StringIO()

    with patch("chat.connectors.lifecycle.retired_slugs", return_value=[]):
        call_command("retire_connectors", stdout=out)

    assert out.getvalue() == "No connector is declared retired.\n"
