"""Tests for chat.turn.event_mapper.TurnEventMapper."""

from unittest.mock import MagicMock

from pydantic_ai.messages import FunctionToolResultEvent, ToolReturnPart

from chat.turn.event_mapper import TurnEventMapper
from chat.vercel_ai_sdk.core import events_v4


def _mapper(seen_source_urls=None):
    return TurnEventMapper(
        trail=MagicMock(),
        meter=MagicMock(),
        check_stop=MagicMock(),
        model_configuration=MagicMock(),
        supports_streaming=True,
        fake_streaming_delay=0,
        connectors=MagicMock(take_outages=MagicMock(return_value=[])),
        seen_source_urls=seen_source_urls or set(),
        source_titles={},
    )


def test_a_source_returned_by_two_tool_calls_is_cited_once():
    """A URL already cited this turn, by the Docs link or another tool call, is skipped."""
    mapper = _mapper(seen_source_urls={"https://docs.example.com/docs/1/"})

    def search_result(*urls):
        part = ToolReturnPart(tool_name="web_search", content="", metadata={"sources": list(urls)})
        return FunctionToolResultEvent(part=part)

    events = [
        event
        for result in (
            search_result("https://a.example/", "https://docs.example.com/docs/1/"),
            search_result("https://a.example/", "https://b.example/"),
        )
        for event in mapper._tool_result_events(result)  # pylint: disable=protected-access
    ]

    cited = [event.url for event in events if isinstance(event, events_v4.SourcePart)]
    assert cited == ["https://a.example/", "https://b.example/"]
    assert [source.url for source in mapper.state.ui_sources] == cited


def test_a_tool_retry_streams_its_message_without_sources():
    """A retry (a ToolReturnPart since pydantic-ai 2.60) streams the retry text
    as the tool result and never cites the sources its metadata may carry."""
    mapper = _mapper()
    part = ToolReturnPart(
        tool_name="web_search",
        content="Fix the arguments and try again.",
        tool_call_id="call_1",
        metadata={"sources": ["https://a.example/"]},
        outcome="retried",
    )

    events = list(mapper._tool_result_events(FunctionToolResultEvent(part=part)))  # pylint: disable=protected-access

    assert events == [
        events_v4.ToolResultPart(tool_call_id="call_1", result="Fix the arguments and try again.")
    ]
    assert mapper.state.ui_sources == []
