"""The connectors a deployment offers, as they stand for one user's turn.

data.gouv is the only one for now, from its own settings. The caller never
names a connector: a new one is added here, not in the agent or the stream.
"""

from uuid import UUID

from core.models import User

from chat.connectors.datagouv import datagouv_connector
from chat.connectors.turn import TurnConnectors


def turn_connectors(user: User, conversation_pk: UUID) -> TurnConnectors:
    """Every connector of this user's turn, in declaration order.

    Blocks, like the cohort check each connector runs: callers must stay off
    the event loop.
    """
    return TurnConnectors(
        connectors=[datagouv_connector(user, conversation_pk)],
        conversation_pk=conversation_pk,
    )
