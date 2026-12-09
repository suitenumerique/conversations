"""System checks on the MCP connector declarations (chat.E101, chat.W101)."""

import json

from django.core.management import call_command
from django.core.management.base import SystemCheckError

import pytest

from chat.checks import (
    REMOVED_DATAGOUV_SETTINGS,
    check_connector_declarations,
    check_removed_datagouv_settings,
)
from chat.tests.connectors.declarations import datagouv_declaration

OTHER = {
    "slug": "other",
    "name": "Other",
    "url": "https://mcp.other.example/mcp",
    "tier": "partner",
    "instructions": "Use the Other tools for other things.",
}


def _without(declaration, field):
    return {key: value for key, value in declaration.items() if key != field}


# --- chat.E101 ----------------------------------------------------------------


@pytest.mark.parametrize("value", ["", "[]", json.dumps([datagouv_declaration(), OTHER])])
def test_valid_declarations_pass(settings, value):
    """No connector, or only good ones: nothing to report."""
    settings.MCP_CONNECTORS = value

    assert not check_connector_declarations(None)


@pytest.mark.parametrize(
    ("value", "reason"),
    [
        ('[{"slug": "datagouv",]', "not valid JSON"),
        ([datagouv_declaration(typo=1)], "unknown fields: typo"),
        ([_without(datagouv_declaration(), "tier")], "missing: tier"),
        ([datagouv_declaration(slug="Data-Gouv")], "Data-Gouv"),
        ([datagouv_declaration(), datagouv_declaration()], "duplicates 'datagouv'"),
        (
            [datagouv_declaration(slug="data"), datagouv_declaration(slug="data_gouv")],
            "overlaps the prefix of 'data'",
        ),
        ([datagouv_declaration(feature_flag="no_such_flag")], "unknown feature flag"),
    ],
)
def test_a_bad_declaration_is_an_error(settings, value, reason):
    """Each way a declaration is refused at runtime fails the check, saying why."""
    settings.MCP_CONNECTORS = value

    (error,) = check_connector_declarations(None)

    assert error.id == "chat.E101"
    assert error.is_serious()
    assert reason in error.msg


def test_each_refused_declaration_is_its_own_error(settings):
    """Two bad declarations, two errors; the good one is not reported."""
    settings.MCP_CONNECTORS = [
        datagouv_declaration(tier="unknown"),
        OTHER,
        {**OTHER, "slug": "third", "url": "not a url"},
    ]

    errors = check_connector_declarations(None)

    assert [error.id for error in errors] == ["chat.E101", "chat.E101"]
    assert errors[0].msg.startswith("MCP_CONNECTORS[0]")
    assert errors[1].msg.startswith("MCP_CONNECTORS[2]")


@pytest.mark.django_db
def test_manage_py_check_fails_on_a_bad_declaration(settings):
    """`manage.py check`, and `migrate` which runs it, exit on the error."""
    settings.MCP_CONNECTORS = "[not json"

    with pytest.raises(SystemCheckError, match="chat.E101"):
        call_command("check")


@pytest.mark.django_db
def test_the_database_wait_ignores_connector_declarations(settings):
    """Helm waits for the database with `check --tag database`: a bad
    declaration must not keep that loop waiting forever."""
    settings.MCP_CONNECTORS = "[not json"

    call_command("check", "--database", "default", "--tag", "database")


# --- chat.W101 ----------------------------------------------------------------


def test_no_warning_without_the_old_settings(monkeypatch):
    """A deployment that never set them, or removed them, is not warned."""
    for name in REMOVED_DATAGOUV_SETTINGS:
        monkeypatch.delenv(name, raising=False)

    assert not check_removed_datagouv_settings(None)


def test_a_leftover_datagouv_setting_warns(monkeypatch):
    """Still set, even empty: they are ignored, and the deployment is told so."""
    monkeypatch.setenv("DATAGOUV_CONNECTOR_URL", "https://mcp.data.gouv.fr/mcp")
    monkeypatch.setenv("DATAGOUV_CONNECTOR_READ_TIMEOUT", "")
    monkeypatch.delenv("DATAGOUV_CONNECTOR_INIT_TIMEOUT", raising=False)

    (warning,) = check_removed_datagouv_settings(None)

    assert warning.id == "chat.W101"
    assert not warning.is_serious()
    assert "DATAGOUV_CONNECTOR_URL, DATAGOUV_CONNECTOR_READ_TIMEOUT" in warning.msg
    assert "MCP_CONNECTORS" in warning.hint
