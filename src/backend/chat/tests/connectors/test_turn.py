"""`UserConnector` and `TurnConnectors`: a user's connectors for one turn (#1009, #1010)."""

import logging
from dataclasses import replace
from unittest.mock import patch
from uuid import uuid4

import pytest

from chat.connectors.definition import ConnectorDefinition, Tier
from chat.connectors.turn import TurnConnectors, UserConnector, prefixes_overlap
from chat.factories import UserFactory

pytestmark = pytest.mark.django_db

DEFINITION = ConnectorDefinition(
    slug="example",
    name="Example",
    url="https://mcp.example.org/mcp",
    tier=Tier.INTERNAL,
    instructions="Use the Example tools for examples.",
    feature_flag="example_connector",
)


def _connector(*, in_cohort, opted_in, definition=DEFINITION):
    """`UserConnector` for a user in the cohort or not."""
    with patch("chat.connectors.turn.is_feature_enabled", return_value=in_cohort) as flag:
        connector = UserConnector.for_user(
            UserFactory(),
            uuid4(),
            connector_id="example",
            definition=definition,
            opted_in=opted_in,
        )
    return connector, flag


def test_any_definition_is_used_once_its_gates_pass():
    """Declared, in the cohort and opted in: its own toolset and instructions."""
    connector, flag = _connector(in_cohort=True, opted_in=True)

    assert flag.call_args.args[1] == "example_connector"
    assert connector.available
    (toolset,) = connector.toolsets()
    assert toolset.prefix == "example"
    assert connector.instruction() == DEFINITION.instructions


def test_a_force_stands_in_for_the_opt_in():
    """Forcing is consent for one turn."""
    connector, _ = _connector(in_cohort=True, opted_in=False)
    assert not connector.toolsets()

    connector.force()

    assert len(connector.toolsets()) == 1
    assert connector.instruction() == DEFINITION.forced_instruction


@pytest.mark.parametrize(
    "in_cohort, definition", [(False, DEFINITION), (True, None)], ids=["no cohort", "not declared"]
)
def test_a_force_never_widens_access(in_cohort, definition):
    """Outside the cohort, or not declared, a force changes nothing."""
    connector, _ = _connector(in_cohort=in_cohort, opted_in=True, definition=definition)

    connector.force()

    assert not connector.enabled
    assert not connector.forced
    assert not connector.toolsets()


def test_no_feature_flag_means_everyone():
    """A definition without a flag is not gated to a cohort."""
    connector, flag = _connector(
        in_cohort=False, opted_in=True, definition=replace(DEFINITION, feature_flag=None)
    )

    flag.assert_not_called()
    assert connector.available


def _enabled(slug, *, opted_in=True):
    """A connector the gates allow, named `slug` in code and in its tool prefix."""
    return UserConnector(
        connector_id=slug,
        conversation_pk=uuid4(),
        definition=replace(DEFINITION, slug=slug),
        enabled=True,
        opted_in=opted_in,
    )


def _turn(*connectors):
    """The turn's connectors, in the order given."""
    return TurnConnectors(connectors=list(connectors), conversation_pk=uuid4())


def _events(caplog, *names):
    """The connector log lines with these event names."""
    return [
        record.msg
        for record in caplog.records
        if record.name == "chat.mcp_servers" and record.msg["event"] in names
    ]


def test_a_turn_forces_each_connector_by_its_slug():
    """A force reaches the connector it names, and only that one."""
    first, second = _enabled("first", opted_in=False), _enabled("second", opted_in=False)
    turn = _turn(first, second)

    turn.force(["second"])

    assert turn.forced() == [second]
    assert not first.toolsets()
    assert len(second.toolsets()) == 1


def test_a_force_on_an_undeclared_connector_is_logged_and_dropped(caplog):
    """A force never conjures a connector the turn does not hold."""
    connector = _enabled("first", opted_in=False)
    turn = _turn(connector)

    with caplog.at_level(logging.WARNING, logger="chat.mcp_servers"):
        turn.force(["unknown"])

    assert turn.forced() == []
    assert not connector.toolsets()
    assert [
        event["connector_id"] for event in _events(caplog, "connector_forced_but_not_declared")
    ] == ["unknown"]


def test_each_outage_is_its_own_notice():
    """One connector's outage never hides another's, and each is told once."""
    first, second, third = _enabled("first"), _enabled("second"), _enabled("third")
    turn = _turn(first, second, third)
    turn.force(["first", "second", "third"])
    for connector in (first, second, third):
        connector.mark_connected(True)

    first.record_call_outage("first_search")
    third.record_call_outage("third_search")

    assert turn.take_outages() == [first, third]
    assert turn.take_outages() == []
    assert not second.unreachable


@pytest.mark.parametrize(
    "slug, other, overlap",
    [
        ("data", "data", True),
        ("data", "data_gouv", True),
        ("data_gouv", "data", True),
        ("data", "datagouv", False),
        ("datagouv", "insee", False),
    ],
)
def test_prefixes_overlap_when_a_tool_name_could_belong_to_both(slug, other, overlap):
    """`data_gouv_search` is `data`'s `gouv_search` and `data_gouv`'s `search`."""
    assert prefixes_overlap(slug, other) is overlap


def test_a_slug_whose_prefix_overlaps_an_earlier_one_is_refused(caplog):
    """The first declared keeps its tools; the later one is left out of the turn."""
    data, datagouv, data_gouv = _enabled("data"), _enabled("datagouv"), _enabled("data_gouv")

    with caplog.at_level(logging.ERROR, logger="chat.mcp_servers"):
        turn = _turn(data, datagouv, data_gouv)

    assert list(turn) == [data, datagouv]
    assert turn.get("data_gouv") is None
    assert [
        (event["connector_id"], event["kept_connector_id"])
        for event in _events(caplog, "connector_prefix_overlap")
    ] == [("data_gouv", "data")]
