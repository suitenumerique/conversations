"""`UserConnector`: one connector's per-turn state, for any definition (#1009)."""

from dataclasses import replace
from unittest.mock import patch
from uuid import uuid4

import pytest

from chat.connectors.definition import ConnectorDefinition, Tier
from chat.connectors.turn import UserConnector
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
