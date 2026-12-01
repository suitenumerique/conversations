"""How a connector we cannot reach shows itself."""

import httpx
from mcp.shared.exceptions import McpError

# How an unreachable connector surfaces: RuntimeError for refused connections and
# handshake timeouts, McpError and httpx errors passed through by the MCP client,
# TimeoutError from the budget enter_mcp_toolsets puts on the connection.
CONNECTOR_UNAVAILABLE_ERRORS = (RuntimeError, McpError, httpx.HTTPError, TimeoutError)


def is_connector_unreachable(error: BaseException) -> bool:
    """Whether a failed tool call means the server could not be reached.

    A tool that answers with an error is not an outage. Exception groups and
    `__cause__` chains are followed; `__context__` is not, as it is incidental.
    """
    if isinstance(error, BaseExceptionGroup):
        return any(is_connector_unreachable(nested) for nested in error.exceptions)
    if isinstance(error, CONNECTOR_UNAVAILABLE_ERRORS):
        return True
    return error.__cause__ is not None and is_connector_unreachable(error.__cause__)
