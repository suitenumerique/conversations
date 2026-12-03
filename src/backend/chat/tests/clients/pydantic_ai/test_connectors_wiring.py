"""Several connectors in one turn, each failing on its own (#1010)."""

# pylint: disable=protected-access  # tests intentionally access private members

from contextlib import AsyncExitStack, asynccontextmanager
from dataclasses import replace
from unittest.mock import AsyncMock, MagicMock, patch
from uuid import uuid4

import pytest
from pydantic_ai.messages import FunctionToolResultEvent, ToolReturnPart

from chat.clients.pydantic_ai import AIAgentService
from chat.connectors.definition import ConnectorDefinition, Tier
from chat.connectors.turn import TurnConnectors, UserConnector
from chat.factories import ChatConversationFactory
from chat.turn.event_mapper import CONNECTOR_UNAVAILABLE_EVENT_TYPE, TurnEventMapper
from chat.vercel_ai_sdk.core import events_v4

pytestmark = pytest.mark.django_db

DEFINITION = ConnectorDefinition(
    slug="example",
    name="Example",
    url="https://mcp.example.org/mcp",
    tier=Tier.INTERNAL,
    instructions="Use the Example tools for examples.",
)


def _connector(slug, *, init_timeout, opted_in=False):
    """A connector the gates allow, with its own connection deadline."""
    return UserConnector(
        connector_id=slug,
        conversation_pk=uuid4(),
        definition=replace(DEFINITION, slug=slug, name=slug.title(), init_timeout=init_timeout),
        enabled=True,
        opted_in=opted_in,
    )


@pytest.fixture(name="service")
def service_fixture():
    """A service whose turn holds two connectors: `up` and `down`."""
    conversation = ChatConversationFactory()
    service = AIAgentService(
        conversation=conversation,
        user=conversation.owner,
        model_hrid=None,
        language="en-us",
    )
    service._connectors = TurnConnectors(
        connectors=[
            _connector("down", init_timeout=1.0),
            _connector("up", init_timeout=2.0),
        ],
        conversation_pk=conversation.pk,
    )
    return service


async def _enter_where_down_is_unreachable(_stack, toolsets, **_kwargs):
    """`enter_mcp_toolsets`, with the `down` server refusing every connection."""
    return [toolset for toolset in toolsets if toolset.prefix != "down"]


def _notices(events):
    """The connector ids of the connector-unavailable notices among the events."""
    return [
        event.data[0]["connector_id"]
        for event in events
        if isinstance(event, events_v4.DataPart)
        and event.data[0]["type"] == CONNECTOR_UNAVAILABLE_EVENT_TYPE
    ]


async def _enter_and_settle(service, force_connectors):
    """Enter the turn's connectors and settle the forced ones, as _stream_agent_run does."""
    with (
        patch(
            "chat.clients.pydantic_ai.enter_mcp_toolsets",
            new=AsyncMock(side_effect=_enter_where_down_is_unreachable),
        ) as enter,
        patch("chat.clients.pydantic_ai.acapture_event", new=AsyncMock()) as capture,
    ):
        async with AsyncExitStack() as stack:
            toolsets, connected = await service._enter_connector_toolsets(stack, force_connectors)
            events = [event async for event in service._settle_forced_connectors(connected)]
    return toolsets, connected, events, enter, capture


@pytest.mark.asyncio
async def test_one_connector_down_never_drops_the_others(service):
    """The reachable connector keeps its tools; only the unreachable one is lost."""
    toolsets, connected, _, _, _ = await _enter_and_settle(service, ["down", "up"])

    assert [toolset.prefix for toolset in toolsets] == ["up"]
    assert connected == {"down": False, "up": True}


@pytest.mark.asyncio
async def test_each_connector_is_entered_on_its_own_deadline(service):
    """A slow connector's bound is its own, never shared with the others."""
    _, _, _, enter, _ = await _enter_and_settle(service, ["down", "up"])

    assert [call.kwargs["timeout"] for call in enter.await_args_list] == [1.0, 2.0]


@pytest.mark.asyncio
async def test_a_forced_connector_reports_under_its_own_slug(service):
    """The notice and `connector_forced` name the connector they are about."""
    _, _, events, _, capture = await _enter_and_settle(service, ["down", "up"])

    assert _notices(events) == ["down"]
    assert [call.kwargs["properties"] for call in capture.await_args_list] == [
        {"connector_id": "down", "reachable": False},
        {"connector_id": "up", "reachable": True},
    ]


@pytest.mark.asyncio
async def test_only_the_unreachable_connector_tells_the_model_so(service):
    """The agent is given the unreachable wording of the connector that failed alone."""
    await _enter_and_settle(service, ["down", "up"])

    down, up = service._connectors.get("down"), service._connectors.get("up")
    assert down.unreachable and not up.unreachable
    assert service.conversation_agent._instructions[-1].instruction() == (
        down.definition.unreachable_instruction
    )


@pytest.mark.asyncio
async def test_an_unforced_turn_reports_nothing(service):
    """Connectors the user did not ask for fail silently."""
    for connector in service._connectors:
        connector.opted_in = True

    _, connected, events, _, capture = await _enter_and_settle(service, [])

    assert connected == {"down": False, "up": True}
    assert events == []
    capture.assert_not_awaited()


@pytest.mark.asyncio
async def test_a_failed_tool_call_notices_each_connector_that_went_down(service):
    """Two connectors dropping mid-turn owe two notices, each under its slug."""
    service._connectors.force(["down", "up"])
    for connector in service._connectors:
        connector.mark_connected(True)
        connector.record_call_outage(f"{connector.connector_id}_search")
    failed = ToolReturnPart(
        tool_name="up_search",
        content="Up could not be reached.",
        tool_call_id="call-1",
        outcome="failed",
    )

    @asynccontextmanager
    async def stream(_run_ctx):
        """A tool-call node streaming the one failed result."""

        async def events():
            yield FunctionToolResultEvent(part=failed)

        yield events()

    mapper = TurnEventMapper(
        trail=service._trail,
        meter=service._meter,
        check_stop=AsyncMock(),
        model_configuration=service.conversation_agent.configuration,
        supports_streaming=True,
        fake_streaming_delay=0,
        connectors=service._connectors,
        seen_source_urls=set(),
        source_titles={},
    )
    events = [
        event async for event in mapper._handle_call_tools_node(MagicMock(stream=stream), None)
    ]

    assert _notices(events) == ["down", "up"]
