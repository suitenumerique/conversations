"""The data.gouv.fr connector: its `ConnectorDefinition`, and its `UserConnector`.

Built from its own deployment settings (`DATAGOUV_CONNECTOR_*`), so existing
deployments do not change.
"""

from uuid import UUID

from django.conf import settings

import structlog

from core.models import User

from chat.connectors.definition import ConnectorDefinition, Tier
from chat.connectors.turn import UserConnector

# Named after the module this code came from, so log filters and alerts keyed
# on it keep matching.
logger = structlog.get_logger("chat.mcp_servers")

# The connector's name in code, events and tool names, never shown to a user.
# Mirrored by the frontend, which reads it off the notice.
DATAGOUV_SLUG = "datagouv"

# When the model should reach for the connector's tools. The tools come from
# the MCP server under a `datagouv_` prefix and are not known statically, so the
# instruction names the source rather than one tool.
DATAGOUV_INSTRUCTIONS = (
    "The data.gouv.fr tools search France's open-data catalogue: datasets, "
    "the organisations that publish them, and public APIs. Use them when the "
    "answer depends on official French public data (statistics, registries, "
    "local facilities, prices, figures for a commune or département), or "
    "when the user asks for a dataset, a file or an API. Prefer them over "
    "answering such figures from memory. Do not use them for questions about "
    "other countries, general knowledge, administrative procedures, "
    "writing or coding tasks, or "
    "questions about the user's attached documents."
)


def datagouv_definition() -> ConnectorDefinition | None:
    """data.gouv as a definition, or None when the deployment leaves it out.

    Read from settings on every call, so tests may override them. An empty
    `DATAGOUV_CONNECTOR_URL` keeps the connector inert: not offered, not built,
    never contacted. A malformed value raises ValueError.
    """
    if not settings.DATAGOUV_CONNECTOR_URL:
        return None
    return ConnectorDefinition(
        slug=DATAGOUV_SLUG,
        name="data.gouv.fr",
        url=settings.DATAGOUV_CONNECTOR_URL,
        tier=Tier.PARTNER,
        instructions=DATAGOUV_INSTRUCTIONS,
        init_timeout=settings.DATAGOUV_CONNECTOR_INIT_TIMEOUT,
        read_timeout=settings.DATAGOUV_CONNECTOR_READ_TIMEOUT,
        feature_flag="datagouv_connector",
    )


def datagouv_connector(user: User, conversation_pk: UUID) -> UserConnector:
    """data.gouv as it stands for this user, before the turn says anything.

    The opt-in is the user's `allow_datagouv_connector`. A malformed
    `DATAGOUV_CONNECTOR_URL` disables the connector and is logged, rather than
    raised: an optional connector must never cost users their chat.
    """
    try:
        definition = datagouv_definition()
    except ValueError:
        logger.exception("connector_misconfigured", connector_id=DATAGOUV_SLUG)
        definition = None
    return UserConnector.for_user(
        user,
        conversation_pk,
        connector_id=DATAGOUV_SLUG,
        definition=definition,
        opted_in=user.allow_datagouv_connector,
    )
