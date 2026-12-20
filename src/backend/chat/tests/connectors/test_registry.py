"""Connectors declared in the connectors file, read by the registry."""

import json
from pathlib import Path
from unittest.mock import patch
from uuid import uuid4

import pytest

from core.feature_flags.flags import FeatureToggle

from chat.connectors.registry import (
    connector_definitions,
    declared_connector,
    offered_connectors,
    read_declarations,
    retired_slugs,
    turn_connectors,
)
from chat.factories import UserFactory
from chat.tests.connectors import DATAGOUV_SLUG

pytestmark = pytest.mark.django_db

OTHER = {
    "slug": "other",
    "name": "Other",
    "url": "https://mcp.other.example/mcp",
    "tier": "partner",
    "instructions": "Use the Other tools for other things.",
}


def _slugs(definitions):
    return [definition.slug for definition in definitions]


def _only_error(declare_connectors, value):
    """Declare `value`; return the single error the registry reports, offering nothing."""
    declare_connectors(value)
    declarations = read_declarations()
    assert not declarations.definitions
    (error,) = declarations.errors
    return error


# --- Reading the file --------------------------------------------------------


def test_an_empty_array_offers_no_connector(declare_connectors):
    """No connector is built or contacted, and nothing is wrong."""
    declare_connectors([])

    assert not read_declarations().definitions
    assert not read_declarations().errors


def test_the_file_is_read_as_json(declare_connectors, datagouv_declaration):
    """A deployment writes a JSON array in its connectors file."""
    declare_connectors([datagouv_declaration(), OTHER])

    assert _slugs(connector_definitions()) == [DATAGOUV_SLUG, "other"]


def test_the_file_is_read_again_on_every_turn(declare_connectors, datagouv_declaration):
    """An edited file takes effect without a restart."""
    path = declare_connectors([OTHER])
    assert _slugs(connector_definitions()) == ["other"]

    Path(path).write_text(json.dumps([datagouv_declaration()]), encoding="utf-8")

    assert _slugs(connector_definitions()) == [DATAGOUV_SLUG]


def test_a_missing_file_is_refused(settings, tmp_path):
    """A path that names no file offers nothing, and says which path."""
    settings.MCP_CONNECTORS_FILE_PATH = str(tmp_path / "missing.json")

    (error,) = read_declarations().errors

    assert error == f"{tmp_path / 'missing.json'} cannot be read: No such file or directory."


@pytest.mark.parametrize("value", ["", "   ", '[{"slug": "datagouv",]'])
def test_invalid_json_is_refused(declare_connectors, value):
    """An empty or malformed file offers nothing, and says why."""
    assert "is not valid JSON" in _only_error(declare_connectors, value)


@pytest.mark.parametrize("value", ['{"slug": "datagouv"}', '"datagouv"', {"slug": "datagouv"}])
def test_anything_but_an_array_is_refused(declare_connectors, value):
    """The file holds a list of declarations, even for one connector."""
    assert "must hold a JSON array" in _only_error(declare_connectors, value)


def test_the_tracked_default_file_declares_datagouv(settings):
    """The file the image ships, read when no path is set: data.gouv, behind its cohort."""
    settings.MCP_CONNECTORS_FILE_PATH = str(
        Path(settings.BASE_DIR) / "conversations/configuration/mcp/default.json"
    )

    declarations = read_declarations()

    assert not declarations.errors
    (definition,) = declarations.definitions
    assert definition.slug == DATAGOUV_SLUG
    assert definition.feature_flag == "datagouv_connector"


# --- Feature flag -------------------------------------------------------------


def test_an_unknown_feature_flag_is_refused(declare_connectors):
    """It would raise on every turn; it is refused with its declaration."""
    error = _only_error(declare_connectors, [{**OTHER, "feature_flag": "other_connector"}])

    assert "unknown feature flag 'other_connector'" in error


def test_an_existing_feature_flag_is_accepted(declare_connectors):
    """A flag `FEATURE_FLAGS` knows gates the connector."""
    declare_connectors([{**OTHER, "feature_flag": "web_search"}])

    assert _slugs(connector_definitions()) == ["other"]


# --- Several declarations -----------------------------------------------------


def test_a_duplicate_slug_keeps_the_first_declaration(declare_connectors):
    """The later declaration is refused, named by its position."""
    path = declare_connectors([OTHER, {**OTHER, "url": "https://elsewhere.example/mcp"}])

    declarations = read_declarations()

    assert [d.url for d in declarations.definitions] == [OTHER["url"]]
    (error,) = declarations.errors
    assert error.startswith(f"{path}[1]: ")
    assert "'other' duplicates 'other'" in error


def test_an_overlapping_tool_prefix_keeps_the_first_declaration(declare_connectors):
    """`data` and `data_gouv` both claim `data_gouv_search`."""
    declare_connectors([{**OTHER, "slug": "data"}, {**OTHER, "slug": "data_gouv"}])

    declarations = read_declarations()

    assert _slugs(declarations.definitions) == ["data"]
    (error,) = declarations.errors
    assert "'data_gouv' overlaps the prefix of 'data'" in error


def test_a_bad_declaration_never_costs_the_others(declare_connectors, datagouv_declaration):
    """Each declaration is refused on its own, and named by its position."""
    path = declare_connectors([{**OTHER, "slug": "Broken"}, datagouv_declaration(), OTHER])

    declarations = read_declarations()

    assert _slugs(declarations.definitions) == [DATAGOUV_SLUG, "other"]
    (error,) = declarations.errors
    assert error.startswith(f"{path}[0]: ")


def test_refusals_are_logged_at_runtime(declare_connectors, datagouv_declaration):
    """A refused declaration is logged; the valid ones are still offered."""
    declare_connectors([{**OTHER, "tier": "trusted"}, datagouv_declaration()])

    with patch("chat.connectors.registry.logger") as logger:
        definitions = connector_definitions()

    assert _slugs(definitions) == [DATAGOUV_SLUG]
    logger.error.assert_called_once()
    assert logger.error.call_args.args == ("connector_declaration_refused",)


# --- A user's turn ------------------------------------------------------------


def test_a_turn_holds_every_declared_connector_in_order(
    declare_connectors, feature_flags, datagouv_declaration
):
    """A second connector needs no code change: declared, it is in the turn."""
    feature_flags.datagouv_connector = FeatureToggle.ENABLED
    declare_connectors([OTHER, datagouv_declaration()])
    user = UserFactory(allowed_connectors=["datagouv"])

    connectors = turn_connectors(user, uuid4())

    assert [c.connector_id for c in connectors] == ["other", DATAGOUV_SLUG]
    assert all(c.enabled for c in connectors)


def test_a_second_connector_is_built_under_its_own_prefix_when_forced(declare_connectors):
    """Its tools and wordings come from its own declaration."""
    declare_connectors([OTHER])
    connectors = turn_connectors(UserFactory(), uuid4())

    connectors.force(["other"])

    (toolset,) = connectors.get("other").toolsets()
    assert toolset.prefix == "other"
    assert toolset.unreachable_message == (
        "Other could not be reached. Do not call its tools again for this request."
    )


def test_the_opt_in_is_keyed_on_the_slug(declare_connectors):
    """Any declared connector has a standing opt-in: its slug in `allowed_connectors`."""
    declare_connectors([OTHER])

    opted_in = declared_connector(UserFactory(allowed_connectors=["other"]), uuid4(), "other")
    not_opted_in = declared_connector(UserFactory(allowed_connectors=[]), uuid4(), "other")

    assert opted_in.available
    assert opted_in.toolsets()
    assert not not_opted_in.available
    assert not not_opted_in.toolsets()


def test_offered_connectors_are_declared_and_in_the_cohort(
    declare_connectors, feature_flags, datagouv_declaration
):
    """What a user may switch on: the cohort flag hides a declared connector."""
    feature_flags.datagouv_connector = FeatureToggle.DISABLED
    declare_connectors([datagouv_declaration(), OTHER])

    assert _slugs(offered_connectors(UserFactory())) == ["other"]

    feature_flags.datagouv_connector = FeatureToggle.ENABLED

    assert _slugs(offered_connectors(UserFactory())) == [DATAGOUV_SLUG, "other"]


def test_the_cohort_flag_gates_a_declared_connector(
    declare_connectors, feature_flags, datagouv_declaration
):
    """A declared connector outside its cohort is never enabled."""
    feature_flags.datagouv_connector = FeatureToggle.DISABLED
    declare_connectors([datagouv_declaration()])

    connector = declared_connector(
        UserFactory(allowed_connectors=["datagouv"]), uuid4(), "datagouv"
    )

    assert connector.definition is not None
    assert not connector.enabled


def test_an_undeclared_slug_is_never_enabled(declare_connectors):
    """A slug the deployment does not declare is never built or contacted."""
    declare_connectors([OTHER])

    connector = declared_connector(
        UserFactory(allowed_connectors=["datagouv"]), uuid4(), "datagouv"
    )

    assert connector.definition is None
    assert not connector.enabled
    assert not connector.toolsets()


# --- A retired connector ------------------------------------------------------


RETIRED = {**OTHER, "slug": "old", "name": "Old", "retired": True}


def test_a_retired_connector_is_never_offered_or_used(declare_connectors):
    """Not listed, not offered, and even an opted-in user's force reaches nothing."""
    declare_connectors([RETIRED, OTHER])
    user = UserFactory(allowed_connectors=["old"])

    assert _slugs(connector_definitions()) == ["other"]
    assert _slugs(offered_connectors(user)) == ["other"]
    assert retired_slugs() == ["old"]

    connectors = turn_connectors(user, uuid4())
    connectors.force(["old"])

    assert [c.connector_id for c in connectors] == ["other"]
    retired = declared_connector(user, uuid4(), "old")
    assert retired.definition is None
    assert not retired.enabled
    assert not retired.toolsets()


def test_a_retired_slug_stays_reserved(declare_connectors):
    """A new connector cannot take the slug back, so old opt-ins never reach it."""
    declare_connectors([RETIRED, {**OTHER, "slug": "old"}])

    declarations = read_declarations()

    assert retired_slugs() == ["old"]
    assert len(declarations.errors) == 1
    assert "duplicates 'old'" in declarations.errors[0]
