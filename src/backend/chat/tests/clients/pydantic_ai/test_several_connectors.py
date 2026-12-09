"""Several connectors in one turn, each failing on its own (#1129)."""

# pylint: disable=protected-access  # tests intentionally access private members

import asyncio
import logging
from contextlib import AsyncExitStack
from dataclasses import dataclass, field, replace
from unittest.mock import AsyncMock, patch

import pytest

from chat.ai_sdk_types import UIMessage
from chat.clients.pydantic_ai import AIAgentService
from chat.connectors.definition import ConnectorDefinition, Tier
from chat.connectors.turn import TurnConnectors, UserConnector
from chat.factories import ChatConversationFactory
from chat.tests.clients.pydantic_ai.test_run_agent_summary import _run_agent_patches
from chat.turn.event_mapper import CONNECTOR_UNAVAILABLE_EVENT_TYPE
from chat.vercel_ai_sdk.core import events_v4

pytestmark = pytest.mark.django_db

DEFINITION = ConnectorDefinition(
    slug="example",
    name="Example",
    url="https://mcp.example.org/mcp",
    tier=Tier.INTERNAL,
    instructions="Use the Example tools for examples.",
    init_timeout=5.0,
)


class _FakeToolset:
    """A connector's toolset as `enter_mcp_toolsets` sees it: something to enter.

    `fails` raises the way a refused connection does; `stalls` never answers,
    so only the connector's own deadline gets the turn past it.
    """

    def __init__(self, prefix, *, fails=False, stalls=False):
        self.prefix = prefix
        self.fails = fails
        self.stalls = stalls

    async def __aenter__(self):
        if self.stalls:
            await asyncio.Event().wait()
        if self.fails:
            raise RuntimeError(f"{self.prefix} refused the connection")
        return self

    async def __aexit__(self, *_exc):
        return False


@dataclass
class _FakeConnector(UserConnector):
    """A connector that hands over its own fake toolset instead of an MCP client.

    A subclass, not a method set on a `UserConnector`: pylint would then infer
    that every `UserConnector.toolsets()` may return a `_FakeToolset`.
    """

    fake: _FakeToolset | None = field(default=None, kw_only=True)

    def toolsets(self):
        return [self.fake] if self.available or self.forced else []


def _connector(conversation_pk, slug, *, opted_in=False, init_timeout=5.0, **toolset):
    """A connector the gates allow, whose toolset behaves as `toolset` says."""
    return _FakeConnector(
        connector_id=slug,
        conversation_pk=conversation_pk,
        definition=replace(DEFINITION, slug=slug, init_timeout=init_timeout),
        enabled=True,
        opted_in=opted_in,
        fake=_FakeToolset(slug, **toolset),
    )


@pytest.fixture(name="service")
def service_fixture():
    """An agent service; each test hands it the connectors of its turn."""
    conversation = ChatConversationFactory()
    return AIAgentService(
        conversation=conversation,
        user=conversation.owner,
        model_hrid=None,
        language="en-us",
    )


def _hold(service, *connectors):
    """Make `connectors` the service's connectors for this turn."""
    service._connectors = TurnConnectors(
        connectors=list(connectors), conversation_pk=service.conversation.pk
    )


def _notice_slugs(events):
    """The slugs named by the connector-unavailable notices among `events`."""
    return [
        event.data[0]["connector_id"]
        for event in events
        if isinstance(event, events_v4.DataPart)
        and event.data[0]["type"] == CONNECTOR_UNAVAILABLE_EVENT_TYPE
    ]


@pytest.mark.asyncio
async def test_a_stalled_connector_costs_the_turn_only_its_own_tools(service, caplog):
    """Each connector connects on its own deadline; one down never drops the others."""
    pk = service.conversation.pk
    _hold(
        service,
        _connector(pk, "stalled", opted_in=True, stalls=True, init_timeout=0.05),
        _connector(pk, "refused", opted_in=True, fails=True),
        _connector(pk, "healthy", opted_in=True),
    )

    with caplog.at_level(logging.WARNING, logger="chat.mcp_servers"):
        async with AsyncExitStack() as stack:
            toolsets, connected = await asyncio.wait_for(
                service._enter_connector_toolsets(stack, ()), timeout=5
            )

    assert [toolset.prefix for toolset in toolsets] == ["healthy"]
    assert connected == {"stalled": False, "refused": False, "healthy": True}
    assert [
        record.msg["connector_id"]
        for record in caplog.records
        if record.name == "chat.mcp_servers" and record.msg["event"] == "connector_unavailable"
    ] == ["stalled", "refused"]


@pytest.mark.asyncio
async def test_a_connector_without_a_deadline_does_not_lend_one_to_the_others(service):
    """The deadline is the connector's: a slow one with no limit still gets through."""
    pk = service.conversation.pk
    _hold(
        service,
        _connector(pk, "quick", opted_in=True, stalls=True, init_timeout=0.05),
        _connector(pk, "patient", opted_in=True, init_timeout=None),
    )

    async with AsyncExitStack() as stack:
        _toolsets, connected = await service._enter_connector_toolsets(stack, ())

    assert connected == {"quick": False, "patient": True}


@pytest.mark.asyncio
async def test_forcing_several_connectors_reports_each_by_its_slug(service):
    """Notices and analytics name the connector that failed, not the turn's first."""
    pk = service.conversation.pk
    down, up, idle = (
        _connector(pk, "down", fails=True),
        _connector(pk, "up"),
        _connector(pk, "idle"),
    )
    with (
        _run_agent_patches(service),
        patch("chat.clients.pydantic_ai.acapture_event", new=AsyncMock()) as capture,
    ):
        # After the patch stack, which empties the toolsets of the connectors
        # the service holds when it is entered.
        _hold(service, down, up, idle)
        events = [
            event
            async for event in service._run_agent(
                [UIMessage(id="msg-1", role="user", content="Hello", parts=[])],
                force_connectors=["down", "up", "undeclared"],
            )
        ]

    assert _notice_slugs(events) == ["down"]
    assert [call.kwargs["properties"] for call in capture.await_args_list] == [
        {"connector_id": "down", "reachable": False},
        {"connector_id": "up", "reachable": True},
    ]
    assert (down.unreachable, up.unreachable, idle.forced) == (True, False, False)
    assert up.instruction() == up.definition.forced_instruction
