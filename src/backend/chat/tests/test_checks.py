"""System checks of the chat application: chat.E001 and chat.E101."""

from io import StringIO

from django.core.management import call_command
from django.core.management.base import SystemCheckError

import pytest

from core.feature_flags.flags import FeatureToggle

from chat.checks import check_connector_declarations, check_email_url_app

OTHER = {
    "slug": "other",
    "name": "Other",
    "url": "https://mcp.other.example/mcp",
    "tier": "partner",
    "instructions": "Use the Other tools for other things.",
}


def _ids(issues):
    return [issue.id for issue in issues]


# --- chat.E001 ----------------------------------------------------------------


@pytest.mark.parametrize("url", [None, "", "example.com", "ftp://example.com", "https://"])
@pytest.mark.parametrize("toggle", [FeatureToggle.ENABLED, FeatureToggle.DYNAMIC])
def test_check_email_url_app_refuses_what_is_not_a_full_url(settings, feature_flags, toggle, url):
    """Without a scheme and a host, the links of sharing emails go nowhere."""
    feature_flags.project_sharing = toggle
    settings.EMAIL_URL_APP = url

    assert [error.id for error in check_email_url_app(None)] == ["chat.E001"]


def test_check_email_url_app_not_required_without_sharing(settings, feature_flags):
    """No sharing, no email: an instance that does not use it needs no URL to migrate."""
    feature_flags.project_sharing = FeatureToggle.DISABLED
    settings.EMAIL_URL_APP = None

    assert not check_email_url_app(None)


@pytest.mark.parametrize("url", ["https://assistant.example.com", "http://localhost:3000/"])
def test_check_email_url_app_accepts_a_full_url(settings, feature_flags, url):
    """A URL with its scheme and host passes."""
    feature_flags.project_sharing = FeatureToggle.ENABLED
    settings.EMAIL_URL_APP = url

    assert not check_email_url_app(None)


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
