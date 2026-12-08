"""Connectors declared in `MCP_CONNECTORS`, read by the registry (#1010)."""

import json
from unittest.mock import patch
from uuid import uuid4

import pytest

from core.feature_flags.flags import FeatureToggle

from chat.connectors.datagouv import DATAGOUV_SLUG
from chat.connectors.definition import ConnectorDefinition, Tier
from chat.connectors.registry import (
    connector_definitions,
    declared_connector,
    read_declarations,
    turn_connectors,
)
from chat.factories import UserFactory
from chat.tests.connectors.declarations import datagouv_declaration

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


def _only_error(settings, value):
    """Declare `value`; return the single error the registry reports, offering nothing."""
    settings.MCP_CONNECTORS = value
    declarations = read_declarations()
    assert not declarations.definitions
    (error,) = declarations.errors
    return error


# --- Reading the setting -----------------------------------------------------


@pytest.mark.parametrize("value", ["", "   ", "[]", []])
def test_an_empty_setting_offers_no_connector(settings, value):
    """The default: no connector is built or contacted, and nothing is wrong."""
    settings.MCP_CONNECTORS = value

    assert not read_declarations().definitions
    assert not read_declarations().errors


def test_the_setting_is_read_as_json(settings):
    """A deployment writes a JSON array in the environment."""
    settings.MCP_CONNECTORS = json.dumps([datagouv_declaration(), OTHER])

    assert _slugs(connector_definitions()) == [DATAGOUV_SLUG, "other"]


def test_invalid_json_is_refused(settings):
    """A malformed setting offers nothing, and says why."""
    assert "not valid JSON" in _only_error(settings, '[{"slug": "datagouv",]')


@pytest.mark.parametrize("value", ['{"slug": "datagouv"}', '"datagouv"', {"slug": "datagouv"}])
def test_anything_but_an_array_is_refused(settings, value):
    """The setting is a list of declarations, even for one connector."""
    assert "must be a JSON array" in _only_error(settings, value)


# --- One declaration ----------------------------------------------------------


def test_a_declaration_becomes_a_definition_with_default_timeouts():
    """Timeouts left out get the defaults."""
    assert ConnectorDefinition.from_dict(OTHER) == ConnectorDefinition(
        slug="other",
        name="Other",
        url="https://mcp.other.example/mcp",
        tier=Tier.PARTNER,
        instructions="Use the Other tools for other things.",
        init_timeout=5.0,
        read_timeout=30.0,
    )


def test_zero_timeouts_mean_no_limit():
    """`0` means no limit."""
    definition = ConnectorDefinition.from_dict({**OTHER, "init_timeout": 0, "read_timeout": 0})

    assert definition.init_timeout is None
    assert definition.read_timeout is None


def test_a_declaration_must_be_an_object(settings):
    """Each item of the array is one JSON object."""
    assert "must be an object" in _only_error(settings, ["other"])


def test_unknown_fields_are_refused(settings):
    """A typo is never dropped: `feature_flags` would silently open the connector to all."""
    error = _only_error(settings, [{**OTHER, "feature_flags": "datagouv_connector"}])

    assert "unknown fields: feature_flags" in error


@pytest.mark.parametrize("field", ["slug", "name", "url", "tier", "instructions"])
def test_required_fields_are_required(settings, field):
    """A declaration missing a required field is refused whole."""
    declaration = {key: value for key, value in OTHER.items() if key != field}

    assert f"missing: {field}" in _only_error(settings, [declaration])


def test_tier_is_never_defaulted(settings):
    """How far a connector is trusted is a choice, never a default."""
    declaration = {key: value for key, value in OTHER.items() if key != "tier"}

    assert "missing: tier" in _only_error(settings, [declaration])


@pytest.mark.parametrize("tier", ["trusted", "", None, ["partner"]])
def test_an_unknown_tier_is_refused(settings, tier):
    """Only the tiers `Tier` knows."""
    assert "unknown tier" in _only_error(settings, [{**OTHER, "tier": tier}])


@pytest.mark.parametrize("slug", ["Other", "1other", "other-mcp", "o" * 21, "", 7])
def test_bad_slugs_are_refused(settings, slug):
    """The slug is a tool-name prefix: short, lowercase, safe."""
    assert "Invalid connector slug" in _only_error(settings, [{**OTHER, "slug": slug}])


@pytest.mark.parametrize(
    ("field", "value", "message"),
    [
        ("url", "mcp.other.example/mcp", "malformed URL"),
        ("init_timeout", -1, "init_timeout"),
        ("read_timeout", "30", "read_timeout"),
        ("name", " ", "needs a name"),
        ("instructions", "", "needs instructions"),
    ],
)
def test_bad_values_are_refused(settings, field, value, message):
    """Each value is checked as the definition itself checks it."""
    assert message in _only_error(settings, [{**OTHER, field: value}])


def test_an_unknown_feature_flag_is_refused(settings):
    """It would raise on every turn; it is refused with its declaration."""
    error = _only_error(settings, [{**OTHER, "feature_flag": "other_connector"}])

    assert "unknown feature flag 'other_connector'" in error


def test_an_existing_feature_flag_is_accepted(settings):
    """A flag `FEATURE_FLAGS` knows gates the connector."""
    settings.MCP_CONNECTORS = [{**OTHER, "feature_flag": "web_search"}]

    assert _slugs(connector_definitions()) == ["other"]


# --- Several declarations -----------------------------------------------------


def test_a_duplicate_slug_keeps_the_first_declaration(settings):
    """The later declaration is refused, named by its position."""
    settings.MCP_CONNECTORS = [OTHER, {**OTHER, "url": "https://elsewhere.example/mcp"}]

    declarations = read_declarations()

    assert [d.url for d in declarations.definitions] == [OTHER["url"]]
    (error,) = declarations.errors
    assert error.startswith("MCP_CONNECTORS[1]: ")
    assert "'other' duplicates 'other'" in error


def test_an_overlapping_tool_prefix_keeps_the_first_declaration(settings):
    """`data` and `data_gouv` both claim `data_gouv_search`."""
    settings.MCP_CONNECTORS = [{**OTHER, "slug": "data"}, {**OTHER, "slug": "data_gouv"}]

    declarations = read_declarations()

    assert _slugs(declarations.definitions) == ["data"]
    (error,) = declarations.errors
    assert "'data_gouv' overlaps the prefix of 'data'" in error


def test_a_bad_declaration_never_costs_the_others(settings):
    """Each declaration is refused on its own, and named by its position."""
    settings.MCP_CONNECTORS = [{**OTHER, "slug": "Broken"}, datagouv_declaration(), OTHER]

    declarations = read_declarations()

    assert _slugs(declarations.definitions) == [DATAGOUV_SLUG, "other"]
    (error,) = declarations.errors
    assert error.startswith("MCP_CONNECTORS[0]: ")


def test_refusals_are_logged_at_runtime(settings):
    """A refused declaration is logged; the valid ones are still offered."""
    settings.MCP_CONNECTORS = [{**OTHER, "tier": "trusted"}, datagouv_declaration()]

    with patch("chat.connectors.registry.logger") as logger:
        definitions = connector_definitions()

    assert _slugs(definitions) == [DATAGOUV_SLUG]
    logger.error.assert_called_once()
    assert logger.error.call_args.args == ("connector_declaration_refused",)


# --- A user's turn ------------------------------------------------------------


def test_a_turn_holds_every_declared_connector_in_order(settings, feature_flags):
    """A second connector needs no code change: declared, it is in the turn."""
    feature_flags.datagouv_connector = FeatureToggle.ENABLED
    settings.MCP_CONNECTORS = [OTHER, datagouv_declaration()]
    user = UserFactory(allow_datagouv_connector=True)

    connectors = turn_connectors(user, uuid4())

    assert [c.connector_id for c in connectors] == ["other", DATAGOUV_SLUG]
    assert all(c.enabled for c in connectors)


def test_a_second_connector_is_built_under_its_own_prefix_when_forced(settings):
    """Its tools and wordings come from its own declaration."""
    settings.MCP_CONNECTORS = [OTHER]
    connectors = turn_connectors(UserFactory(), uuid4())

    connectors.force(["other"])

    (toolset,) = connectors.get("other").toolsets()
    assert toolset.prefix == "other"
    assert toolset.unreachable_message == (
        "Other could not be reached. Do not call its tools again for this request."
    )


def test_only_datagouv_has_a_standing_opt_in(settings):
    """Other connectors wait for a generic opt-in (#985); until then, only a force reaches them."""
    settings.MCP_CONNECTORS = [OTHER]
    user = UserFactory(allow_datagouv_connector=True)

    other = declared_connector(user, uuid4(), "other")

    assert other.enabled
    assert not other.available
    assert not other.toolsets()


def test_the_cohort_flag_gates_a_declared_connector(settings, feature_flags):
    """A declared connector outside its cohort is never enabled."""
    feature_flags.datagouv_connector = FeatureToggle.DISABLED
    settings.MCP_CONNECTORS = [datagouv_declaration()]

    connector = declared_connector(UserFactory(allow_datagouv_connector=True), uuid4(), "datagouv")

    assert connector.definition is not None
    assert not connector.enabled


def test_an_undeclared_slug_is_never_enabled(settings):
    """A slug the deployment does not declare is never built or contacted."""
    settings.MCP_CONNECTORS = [OTHER]

    connector = declared_connector(UserFactory(allow_datagouv_connector=True), uuid4(), "datagouv")

    assert connector.definition is None
    assert not connector.enabled
    assert not connector.toolsets()
