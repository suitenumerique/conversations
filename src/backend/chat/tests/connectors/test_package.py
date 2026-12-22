"""The connector logs keep the `chat.mcp_servers` logger name until #1176."""

import logging
from contextlib import AsyncExitStack

import pytest

from chat.connectors import runtime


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
