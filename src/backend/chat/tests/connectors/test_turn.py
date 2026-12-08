"""`UserConnector` and `TurnConnectors`: a user's connectors for one turn (#1009)."""

import logging
from dataclasses import replace
from unittest.mock import patch
from uuid import uuid4

import pytest

from chat.connectors.definition import ConnectorDefinition, Tier
from chat.connectors.turn import TurnConnectors, UserConnector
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


def test_a_turn_forces_each_connector_by_its_slug():
    """A force reaches the connector it names, and only that one."""
    first, second = _enabled("first", opted_in=False), _enabled("second", opted_in=False)
    turn = _turn(first, second)

    turn.force(["second", "unknown"])

    assert turn.forced() == [second]
    assert not first.toolsets()
    assert len(second.toolsets()) == 1


def test_a_turn_logs_and_drops_a_force_on_a_connector_it_does_not_hold(caplog):
    """A force never widens access, and a slug the client got wrong is not invisible."""
    turn = _turn(_enabled("first", opted_in=False))

    with caplog.at_level(logging.WARNING, logger="chat.mcp_servers"):
        turn.force(["unknown"])

    assert not turn.forced()
    assert [
        (record.msg["event"], record.msg["connector_id"], record.msg["conversation_id"])
        for record in caplog.records
        if record.name == "chat.mcp_servers"
    ] == [("connector_forced_but_undeclared", "unknown", turn.conversation_pk)]


@pytest.mark.parametrize(
    "slugs",
    [("data", "data"), ("data", "data_gouv"), ("data_gouv", "data"), ("a", "a0", "a_b")],
    ids=["same slug", "prefix first", "prefix last", "not neighbours once sorted"],
)
def test_a_turn_refuses_connectors_whose_tool_prefixes_overlap(slugs):
    """`data` + `gouv_search` and `data_gouv` + `search` would publish one tool name."""
    with pytest.raises(ValueError, match="overlap"):
        _turn(*(_enabled(slug) for slug in slugs))


def test_a_turn_accepts_slugs_that_only_share_letters():
    """`data` and `datagouv` publish `data_…` and `datagouv_…`: no tool can collide."""
    turn = _turn(_enabled("data"), _enabled("datagouv"), _enabled("albert"))

    assert [connector.connector_id for connector in turn] == ["data", "datagouv", "albert"]


def test_a_turn_checks_connectors_it_does_not_configure():
    """An undeclared connector still names its events, so its slug stays its own."""
    unconfigured = replace(_enabled("data"), definition=None, enabled=False)

    with pytest.raises(ValueError, match="overlap"):
        _turn(unconfigured, _enabled("data_gouv"))


def test_each_connector_of_a_turn_owes_its_own_notice():
    """One connector's outage neither hides another's nor is reported for it."""
    first, second, third = _enabled("first"), _enabled("second"), _enabled("third")
    turn = _turn(first, second, third)
    turn.force(["first", "second", "third"])
    for connector in turn:
        connector.mark_connected(True)

    first.record_call_outage("first_search")
    third.record_call_outage("third_search")

    assert turn.take_outages() == [first, third]
    assert turn.take_outages() == []
    assert not second.unreachable
    assert second.instruction() == second.definition.forced_instruction
    assert first.instruction() == first.definition.unreachable_instruction
