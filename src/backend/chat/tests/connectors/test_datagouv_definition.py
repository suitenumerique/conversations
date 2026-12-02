"""data.gouv built as a `ConnectorDefinition` from `DATAGOUV_CONNECTOR_*` (#1008)."""

from unittest.mock import patch
from uuid import uuid4

import pytest
from pydantic_ai.mcp import MCPToolset

from chat.connectors.datagouv import DATAGOUV_INSTRUCTIONS, datagouv_definition
from chat.connectors.definition import ConnectorDefinition, Tier
from chat.factories import UserFactory
from chat.mcp_servers import DataGouvConnector

pytestmark = pytest.mark.django_db

URL = "https://mcp.data.gouv.fr/mcp"


@pytest.fixture(name="_configured")
def configured_fixture(settings):
    """data.gouv configured as a deployment would."""
    settings.DATAGOUV_CONNECTOR_URL = URL
    settings.DATAGOUV_CONNECTOR_INIT_TIMEOUT = 5.0
    settings.DATAGOUV_CONNECTOR_READ_TIMEOUT = 30.0


def test_no_url_means_no_definition(settings):
    """An empty URL keeps the connector inert."""
    settings.DATAGOUV_CONNECTOR_URL = ""

    assert datagouv_definition() is None


def test_the_definition_is_built_from_the_settings(_configured):
    """Every setting reaches the definition; the rest is data.gouv's own."""
    assert datagouv_definition() == ConnectorDefinition(
        slug="datagouv",
        name="data.gouv.fr",
        url=URL,
        tier=Tier.PARTNER,
        instructions=DATAGOUV_INSTRUCTIONS,
        init_timeout=5.0,
        read_timeout=30.0,
        feature_flag="datagouv_connector",
    )


def test_a_malformed_url_setting_is_refused(settings, _configured):
    """A bad deployment value fails loudly instead of reaching the MCP client."""
    settings.DATAGOUV_CONNECTOR_URL = "mcp.data.gouv.fr/mcp"

    with pytest.raises(ValueError, match="malformed URL"):
        datagouv_definition()


def test_a_malformed_url_setting_disables_the_connector(settings, _configured):
    """A bad deployment value is logged, not raised: chat keeps working for everyone."""
    settings.DATAGOUV_CONNECTOR_URL = "https://mcp.data.gouv.fr/mcp\n"

    with patch("chat.mcp_servers.logger") as logger:
        connector = DataGouvConnector.for_user(UserFactory(allow_datagouv_connector=True), uuid4())

    assert connector.definition is None
    assert not connector.enabled
    assert not connector.toolsets()
    logger.exception.assert_called_once_with("connector_misconfigured", connector_id="datagouv")


def test_the_connector_reads_its_definition(_configured):
    """`DataGouvConnector` takes its endpoint, timeouts and wordings from it.

    The derived wordings read exactly as they did when hard-coded.
    """
    connector = DataGouvConnector.for_user(UserFactory(allow_datagouv_connector=True), uuid4())
    definition = connector.definition

    assert definition == datagouv_definition()
    assert connector.connector_id == definition.slug
    assert connector.init_timeout == definition.init_timeout
    assert connector.instruction() == definition.instructions

    with patch("chat.mcp_servers.MCPToolset", wraps=MCPToolset) as mcp_toolset:
        (toolset,) = connector.toolsets()

    mcp_toolset.assert_called_once_with(
        URL, include_instructions=False, init_timeout=5.0, read_timeout=30.0
    )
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
