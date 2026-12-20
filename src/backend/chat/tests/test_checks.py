"""System checks on the connector declarations (chat.E101) and opt-ins (chat.W102, W103)."""

from io import StringIO

from django.core.management import call_command
from django.core.management.base import SystemCheckError

import pytest

from chat.checks import check_connector_declarations, check_held_connector_slugs
from chat.factories import UserFactory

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


def test_no_declaration_raises_nothing(declare_connectors):
    """An empty array: no connector, nothing wrong."""
    declare_connectors([])

    assert not check_connector_declarations()


def test_valid_declarations_raise_nothing(declare_connectors, datagouv_declaration):
    """Declarations the registry accepts pass."""
    declare_connectors([datagouv_declaration(), OTHER])

    assert not check_connector_declarations()


@pytest.mark.parametrize(
    ("value", "reason"),
    [
        ("", "not valid JSON"),
        ('[{"slug": "other",]', "not valid JSON"),
        ('{"slug": "other"}', "must hold a JSON array"),
        ([{**OTHER, "colour": "blue"}], "unknown fields: colour"),
        ([{key: value for key, value in OTHER.items() if key != "tier"}], "missing: tier"),
        ([{**OTHER, "slug": "Other"}], "Invalid connector slug"),
        ([{**OTHER, "slug": 1}], "Invalid connector slug"),
        ([OTHER, OTHER], "duplicates 'other'"),
        ([OTHER, {**OTHER, "slug": "other_more"}], "overlaps the prefix of 'other'"),
        ([{**OTHER, "feature_flag": "other_connector"}], "unknown feature flag"),
    ],
)
def test_a_refused_declaration_is_an_error(declare_connectors, value, reason):
    """Each refusal the registry makes is reported as chat.E101, with its reason."""
    declare_connectors(value)

    (error,) = check_connector_declarations()

    assert error.id == "chat.E101"
    assert error.is_serious()
    assert reason in error.msg
    assert "docs/tools.md#declaring-a-connector" in error.hint


def test_a_missing_file_is_an_error(settings, tmp_path):
    """A path that names no file, as a mount gone wrong would, is reported."""
    settings.MCP_CONNECTORS_FILE_PATH = str(tmp_path / "missing.json")

    (error,) = check_connector_declarations()

    assert error.id == "chat.E101"
    assert error.msg == f"{tmp_path / 'missing.json'} cannot be read: No such file or directory."


def test_each_refused_declaration_is_its_own_error(declare_connectors):
    """Two bad declarations, two errors named by file and position; the good one is not reported."""
    path = declare_connectors([{**OTHER, "slug": "Bad"}, OTHER, {**OTHER, "tier": "public"}])

    errors = check_connector_declarations()

    assert _ids(errors) == ["chat.E101", "chat.E101"]
    assert errors[0].msg.startswith(f"{path}[0]: ")
    assert errors[1].msg.startswith(f"{path}[2]: ")


@pytest.mark.django_db
def test_manage_py_check_fails_on_a_refused_declaration(declare_connectors):
    """`manage.py check`, as the migrate job runs it, stops on the error and shows it."""
    declare_connectors([{**OTHER, "tier": "public"}])

    with pytest.raises(SystemCheckError, match=r"chat\.E101.*unknown tier 'public'"):
        call_command("check", stdout=StringIO(), stderr=StringIO())


# --- chat.W102 and chat.W103 --------------------------------------------------


RETIRED = {**OTHER, "slug": "old", "name": "Old", "retired": True}


@pytest.mark.django_db
def test_opt_ins_matching_connectors_in_use_raise_nothing(declare_connectors):
    """Declared and not retired: nothing to say."""
    declare_connectors([OTHER, RETIRED])
    UserFactory(allowed_connectors=["other"])

    assert not check_held_connector_slugs(databases=["default"])


@pytest.mark.django_db
def test_undeclared_and_retired_opt_ins_are_warned_about(declare_connectors):
    """Each warning names the slugs and how many users hold them."""
    declare_connectors([OTHER, RETIRED])
    UserFactory(allowed_connectors=["offline", "old"])
    UserFactory(allowed_connectors=["offline", "other"])

    warnings = check_held_connector_slugs(databases=["default"])

    assert _ids(warnings) == ["chat.W102", "chat.W103"]
    assert warnings[0].msg == "Users hold opt-ins for undeclared connectors: offline (2 user(s))."
    assert warnings[1].msg == "Users still hold opt-ins for retired connectors: old (1 user(s))."


def test_the_opt_ins_are_only_checked_with_a_database(declare_connectors):
    """A plain `manage.py check` does not query the database."""
    declare_connectors([OTHER])

    assert not check_held_connector_slugs()


@pytest.mark.django_db
def test_opt_ins_are_not_checked_before_their_column_exists(migrator, declare_connectors):
    """The migrate job checks before migrating: a missing column is not an error."""
    declare_connectors([OTHER])
    migrator.apply_initial_migration(("core", "0016_normalize_stored_user_emails"))

    assert not check_held_connector_slugs(databases=["default"])
