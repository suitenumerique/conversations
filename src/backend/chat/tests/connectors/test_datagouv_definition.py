"""data.gouv built as a `ConnectorDefinition` from its declaration in the connectors file."""

from unittest.mock import patch
from uuid import uuid4

import pytest
from pydantic_ai.mcp import MCPToolset

from chat.connectors.definition import ConnectorDefinition, Tier
from chat.connectors.registry import connector_definitions, declared_connector
from chat.connectors.runtime import ConnectorToolset
from chat.factories import UserFactory
from chat.tests.connectors import DATAGOUV_SLUG

pytestmark = pytest.mark.django_db


def _datagouv_definition():
    """data.gouv's definition as the registry offers it, or None."""
    return next((d for d in connector_definitions() if d.slug == DATAGOUV_SLUG), None)


def _datagouv_connector(user):
    """data.gouv for this user. The pk only tags log lines."""
    return declared_connector(user, uuid4(), DATAGOUV_SLUG)


def test_no_declaration_means_no_definition(declare_connectors):
    """A deployment that does not declare data.gouv never builds it."""
    declare_connectors([])

    assert _datagouv_definition() is None


def test_the_definition_is_built_from_the_declaration(declare_datagouv, datagouv_declaration):
    """Every declared field reaches the definition; timeouts default as before."""
    declare_datagouv()
    declaration = datagouv_declaration()

    assert _datagouv_definition() == ConnectorDefinition(
        slug="datagouv",
        name="data.gouv.fr",
        url=declaration["url"],
        tier=Tier.PARTNER,
        instructions=declaration["instructions"],
        init_timeout=5.0,
        read_timeout=30.0,
        feature_flag="datagouv_connector",
    )


def test_a_malformed_url_is_refused(declare_datagouv, datagouv_declaration):
    """A bad deployment value never reaches the MCP client."""
    declare_datagouv(url="mcp.data.gouv.fr/mcp")

    with pytest.raises(ValueError, match="malformed URL"):
        ConnectorDefinition.from_dict(datagouv_declaration(url="mcp.data.gouv.fr/mcp"))
    assert _datagouv_definition() is None


def test_a_malformed_url_disables_the_connector(declare_datagouv):
    """A bad deployment value is logged, not raised: chat keeps working for everyone."""
    declare_datagouv(url="https://mcp.data.gouv.fr/mcp\n")

    with patch("chat.connectors.registry.logger") as logger:
        connector = _datagouv_connector(UserFactory(allowed_connectors=["datagouv"]))

    assert connector.definition is None
    assert not connector.enabled
    assert not connector.toolsets()
    logger.error.assert_called_once()
    assert logger.error.call_args.args == ("connector_declaration_refused",)
    assert "malformed URL" in logger.error.call_args.kwargs["reason"]


def test_the_connector_reads_its_definition(declare_datagouv):
    """The data.gouv `UserConnector` takes its endpoint, timeouts and wordings from it.

    The derived wordings read exactly as they did when hard-coded.
    """
    declare_datagouv()
    connector = _datagouv_connector(UserFactory(allowed_connectors=["datagouv"]))
    definition = connector.definition

    assert definition == _datagouv_definition()
    assert connector.connector_id == definition.slug
    assert connector.init_timeout == definition.init_timeout
    assert connector.instruction() == definition.instructions

    with patch("chat.connectors.turn.MCPToolset", wraps=MCPToolset) as mcp_toolset:
        (toolset,) = connector.toolsets()

    mcp_toolset.assert_called_once_with(
        definition.url, include_instructions=False, init_timeout=5.0, read_timeout=30.0
    )
    assert isinstance(toolset, ConnectorToolset)
    assert toolset.prefix == definition.slug
    assert toolset.unreachable_message == definition.unreachable_message

    assert definition.forced_instruction == (
        "You must use the data.gouv.fr tools before answering the user request."
    )
    assert definition.unreachable_instruction == (
        "data.gouv.fr could not be reached for this request. Answer from your own "
        "knowledge or other tools, and tell the user you could not consult data.gouv.fr."
    )
    assert definition.unreachable_message == (
        "data.gouv.fr could not be reached. Do not call its tools again for this request."
    )
