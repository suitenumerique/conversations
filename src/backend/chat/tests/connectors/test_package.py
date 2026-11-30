"""The move of the generic connector code into `chat.connectors` (#1007)."""

import logging
from contextlib import AsyncExitStack

import pytest

from chat import mcp_servers
from chat.connectors import errors, runtime


def test_old_import_paths_still_work():
    """`chat.mcp_servers` re-exports the moved names, as the same objects."""
    assert mcp_servers.CONNECTOR_UNAVAILABLE_ERRORS is errors.CONNECTOR_UNAVAILABLE_ERRORS
    assert mcp_servers.is_connector_unreachable is errors.is_connector_unreachable
    assert mcp_servers.ConnectorToolset is runtime.ConnectorToolset
    assert mcp_servers.enter_mcp_toolsets is runtime.enter_mcp_toolsets
    assert mcp_servers.UNREACHABLE_MESSAGE is runtime.UNREACHABLE_MESSAGE


class _UnreachableToolset:
    """Stands in for a toolset whose server refuses the connection."""

    prefix = "fake"

    async def __aenter__(self):
        raise RuntimeError("connection refused")

    async def __aexit__(self, *exc):
        return False


@pytest.mark.asyncio
async def test_runtime_logs_keep_the_mcp_servers_logger_name(caplog):
    """Log filters keyed on `chat.mcp_servers` keep matching after the move."""
    with caplog.at_level(logging.WARNING):
        async with AsyncExitStack() as stack:
            connected = await runtime.enter_mcp_toolsets(stack, [_UnreachableToolset()], 1.0)

    assert not connected
    assert [
        record.name
        for record in caplog.records
        if isinstance(record.msg, dict) and record.msg.get("event") == "connector_unavailable"
    ] == ["chat.mcp_servers"]
