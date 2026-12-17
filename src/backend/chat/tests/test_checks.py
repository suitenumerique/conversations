"""System checks on the connector declarations: chat.E101."""

import json
from io import StringIO

from django.core.management import call_command
from django.core.management.base import SystemCheckError

import pytest

from chat.checks import check_connector_declarations

OTHER = {
    "slug": "other",
    "name": "Other",
    "url": "https://mcp.other.example/mcp",
    "tier": "partner",
    "instructions": "Use the Other tools for other things.",
}


def _ids(issues):
    return [issue.id for issue in issues]


# --- chat.E101 ----------------------------------------------------------------


@pytest.mark.parametrize("value", ["", "[]"])
def test_no_declaration_raises_nothing(settings, value):
    """The default: no connector, nothing wrong."""
    settings.MCP_CONNECTORS = value

    assert not check_connector_declarations()


def test_valid_declarations_raise_nothing(settings, datagouv_declaration):
    """Declarations the registry accepts pass."""
    settings.MCP_CONNECTORS = json.dumps([datagouv_declaration(), OTHER])

    assert not check_connector_declarations()


@pytest.mark.parametrize(
    ("value", "reason"),
    [
        ('[{"slug": "other",]', "not valid JSON"),
        ('{"slug": "other"}', "must be a JSON array"),
        ([{**OTHER, "colour": "blue"}], "unknown fields: colour"),
        ([{key: value for key, value in OTHER.items() if key != "tier"}], "missing: tier"),
        ([{**OTHER, "slug": "Other"}], "Invalid connector slug"),
        ([{**OTHER, "slug": 1}], "Invalid connector slug"),
        ([OTHER, OTHER], "duplicates 'other'"),
        ([OTHER, {**OTHER, "slug": "other_more"}], "overlaps the prefix of 'other'"),
        ([{**OTHER, "feature_flag": "other_connector"}], "unknown feature flag"),
    ],
)
def test_a_refused_declaration_is_an_error(settings, value, reason):
    """Each refusal the registry makes is reported as chat.E101, with its reason."""
    settings.MCP_CONNECTORS = value

    (error,) = check_connector_declarations()

    assert error.id == "chat.E101"
    assert error.is_serious()
    assert reason in error.msg
    assert "docs/tools.md#declaring-a-connector" in error.hint


def test_each_refused_declaration_is_its_own_error(settings):
    """Two bad declarations, two errors; the good one in between is not reported."""
    settings.MCP_CONNECTORS = [{**OTHER, "slug": "Bad"}, OTHER, {**OTHER, "tier": "public"}]

    errors = check_connector_declarations()

    assert _ids(errors) == ["chat.E101", "chat.E101"]
    assert errors[0].msg.startswith("MCP_CONNECTORS[0]")
    assert errors[1].msg.startswith("MCP_CONNECTORS[2]")


@pytest.mark.django_db
def test_manage_py_check_fails_on_a_refused_declaration(settings):
    """`manage.py check`, as the migrate job runs it, stops on the error and shows it."""
    settings.MCP_CONNECTORS = [{**OTHER, "tier": "public"}]

    with pytest.raises(SystemCheckError, match=r"chat\.E101.*unknown tier 'public'"):
        call_command("check", stdout=StringIO(), stderr=StringIO())
