"""The toolset the agent sees for a connector, and how it is entered."""

import asyncio
from collections.abc import Callable
from contextlib import AsyncExitStack
from dataclasses import dataclass, field
from typing import Any

import structlog
from pydantic_ai import RunContext
from pydantic_ai.exceptions import ToolFailed
from pydantic_ai.toolsets import AbstractToolset, ToolsetTool, WrapperToolset

from chat.clients.schema import ContextDeps
from chat.connectors.errors import CONNECTOR_UNAVAILABLE_ERRORS, is_connector_unreachable

# What the model is shown in place of a tool result the connector never gave,
# when the caller does not pass the connector's own
# (`ConnectorDefinition.unreachable_message`). Kept for the old import paths.
UNREACHABLE_MESSAGE = (
    "Connector could not be reached. Do not call its tools again for this request."
)

# Named after the module this code came from, so log filters and alerts keyed
# on it keep matching.
logger = structlog.get_logger("chat.mcp_servers")


@dataclass
class ConnectorToolset(WrapperToolset[ContextDeps]):
    """A connector's toolset as the agent sees it: its tools and their instruction.

    It is the tool-call boundary: an outage is reported once, then returned to
    the model as a failed result rather than a retry, and the server is not
    called again for the rest of the turn.
    """

    on_unreachable: Callable[[str], None]
    instructions: Callable[[], str]
    unreachable_message: str = UNREACHABLE_MESSAGE
    down: bool = field(default=False, init=False)
    # Set when listing the tools failed: the turn goes on without them, and
    # the listing is not tried again on the turn's later steps.
    unlisted: bool = field(default=False, init=False)

    @property
    def prefix(self) -> str:
        """The wrapped connector's prefix, so logs still name the connector."""
        return getattr(self.wrapped, "prefix", "unknown")

    async def get_instructions(self, ctx: RunContext[ContextDeps]) -> str:
        """The connector's instruction, read on every model request.

        Never the server's own (`include_instructions=False`).
        """
        return self.instructions()

    async def get_tools(self, ctx: RunContext[ContextDeps]) -> dict[str, ToolsetTool[ContextDeps]]:
        """The connector's tools, or none when the server could not list them.

        Listing is bounded by `read_timeout` like a tool call, and it runs
        outside `call_tool`: left alone, a server that times out here would
        fail the whole turn instead of only its own tools.
        """
        if self.unlisted:
            return {}
        try:
            return await super().get_tools(ctx)
        # Broad on purpose: is_connector_unreachable sorts it, the rest re-raised.
        except Exception as error:  # pylint: disable=broad-except
            if not is_connector_unreachable(error):
                raise
            self.unlisted = True
            self.on_unreachable("list_tools")
            return {}

    async def call_tool(
        self,
        name: str,
        tool_args: dict[str, Any],
        ctx: RunContext[ContextDeps],
        tool: ToolsetTool[ContextDeps],
    ) -> Any:
        if self.down:
            raise ToolFailed(self.unreachable_message)
        try:
            return await super().call_tool(name, tool_args, ctx, tool)
        except Exception as error:
            if not is_connector_unreachable(error):
                raise
            self.down = True
            self.on_unreachable(name)
            raise ToolFailed(self.unreachable_message) from error


async def enter_mcp_toolsets(
    stack: AsyncExitStack,
    toolsets: list[AbstractToolset[ContextDeps]],
    timeout: float | None,
) -> list[AbstractToolset[ContextDeps]]:
    """Connect to each toolset, dropping the ones that cannot be reached.

    A connector that is down is logged and left out of the turn, never failing it.
    `timeout` (None for no limit) bounds the whole connection, transport included,
    which the MCP client's own init_timeout does not.
    """
    connected = []
    for toolset in toolsets:
        try:
            async with asyncio.timeout(timeout):
                connected.append(await stack.enter_async_context(toolset))
        except CONNECTOR_UNAVAILABLE_ERRORS:
            logger.warning(
                "connector_unavailable",
                connector_id=getattr(toolset, "prefix", "unknown"),
                exc_info=True,
            )
    return connected
