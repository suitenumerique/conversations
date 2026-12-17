"""Former home of the connector code, kept for one release.

The generic pieces moved to `chat.connectors`; they are re-exported here so
the old import paths keep working. `DataGouvConnector` became
`chat.connectors.turn.UserConnector`, built for every connector declared in
the connectors file by `chat.connectors.registry`.
"""

from chat.connectors.errors import CONNECTOR_UNAVAILABLE_ERRORS, is_connector_unreachable
from chat.connectors.runtime import UNREACHABLE_MESSAGE, ConnectorToolset, enter_mcp_toolsets

__all__ = [
    "CONNECTOR_UNAVAILABLE_ERRORS",
    "UNREACHABLE_MESSAGE",
    "ConnectorToolset",
    "enter_mcp_toolsets",
    "is_connector_unreachable",
]
