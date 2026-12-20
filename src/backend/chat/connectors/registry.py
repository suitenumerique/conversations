"""The connectors a deployment declares in its connectors file, and one user's turn of them.

The file is the one `MCP_CONNECTORS_FILE_PATH` names. The registry is its only
reader, and reads it again on every turn, so an edited file or a settings
override takes effect without a restart.

A declaration it cannot use as written is refused whole, never offered with
weaker settings (fail closed): it is logged and left out, so one typo never
costs every user their turn.
"""

import json
from dataclasses import dataclass, field
from uuid import UUID

from django.conf import settings

import structlog

from core.feature_flags.flags import FeatureFlags
from core.models import User

from chat.connectors.definition import ConnectorDefinition
from chat.connectors.turn import TurnConnectors, UserConnector, in_cohort, prefixes_overlap

# Named after the module the connector code came from, so log filters and
# alerts keyed on it keep matching.
logger = structlog.get_logger("chat.mcp_servers")


@dataclass(frozen=True)
class ConnectorDeclarations:
    """What the connectors file holds: the usable definitions, and why the rest were refused."""

    definitions: list[ConnectorDefinition] = field(default_factory=list)
    # One message per refused declaration, or one for the whole setting.
    errors: list[str] = field(default_factory=list)


def _raw_declarations(path: str) -> list:
    """The declarations as written in the connectors file.

    Raises ValueError when the file cannot be read or does not hold a JSON array.
    """
    try:
        with open(path, encoding="utf-8") as file:
            raw = json.load(file)
    except OSError as error:
        raise ValueError(f"{path} cannot be read: {error.strerror}.") from error
    except (json.JSONDecodeError, UnicodeDecodeError) as error:
        raise ValueError(f"{path} is not valid JSON: {error}.") from error
    if not isinstance(raw, list):
        raise ValueError(f"{path} must hold a JSON array of connector declarations.")
    return raw


def _check_feature_flag(definition: ConnectorDefinition) -> None:
    """Refuse a cohort flag that does not exist: it would fail on every turn."""
    flag = definition.feature_flag
    known = tuple(FeatureFlags.model_fields)
    if flag is not None and flag not in known:
        raise ValueError(
            f"Connector {definition.slug!r} names an unknown feature flag {flag!r}: "
            f"expected one of {', '.join(known)}."
        )


def read_declarations() -> ConnectorDeclarations:
    """Every declaration in the connectors file, sorted into usable and refused.

    Order is the declaration order. When two slugs are equal, or their tool
    prefixes overlap, the first is kept and the later one refused.
    """
    path = settings.MCP_CONNECTORS_FILE_PATH
    try:
        raw = _raw_declarations(path)
    except ValueError as error:
        return ConnectorDeclarations(errors=[str(error)])

    definitions: list[ConnectorDefinition] = []
    errors: list[str] = []
    for index, data in enumerate(raw):
        try:
            definition = ConnectorDefinition.from_dict(data)
            _check_feature_flag(definition)
        except ValueError as error:
            errors.append(f"{path}[{index}]: {error}")
            continue
        clash = next(
            (kept for kept in definitions if prefixes_overlap(definition.slug, kept.slug)),
            None,
        )
        if clash is not None:
            reason = "duplicates" if clash.slug == definition.slug else "overlaps the prefix of"
            errors.append(
                f"{path}[{index}]: connector {definition.slug!r} {reason} "
                f"{clash.slug!r}, declared first: tool calls could reach the wrong server."
            )
            continue
        definitions.append(definition)
    return ConnectorDeclarations(definitions=definitions, errors=errors)


def connector_definitions() -> list[ConnectorDefinition]:
    """The connectors this deployment offers, each refused declaration logged.

    Retired ones are left out: they only keep their slug reserved.
    """
    declarations = read_declarations()
    for error in declarations.errors:
        logger.error("connector_declaration_refused", reason=error)
    return [d for d in declarations.definitions if not d.retired]


def retired_slugs() -> list[str]:
    """The slugs declared `retired`, in declaration order."""
    return [d.slug for d in read_declarations().definitions if d.retired]


def _opted_in(user: User, slug: str) -> bool:
    """The user's standing consent to a connector, keyed on its slug alone."""
    return slug in (user.allowed_connectors or [])


def offered_connectors(user: User) -> list[ConnectorDefinition]:
    """The connectors this user may switch on: declared, and in their cohort.

    Blocks on a dynamic feature flag, like the turn does.
    """
    return [d for d in connector_definitions() if in_cohort(user, d)]


def user_connector(
    user: User, conversation_pk: UUID, definition: ConnectorDefinition
) -> UserConnector:
    """One declared connector as it stands for this user, before the turn says anything."""
    return UserConnector.for_user(
        user,
        conversation_pk,
        connector_id=definition.slug,
        definition=definition,
        opted_in=_opted_in(user, definition.slug),
    )


def declared_connector(user: User, conversation_pk: UUID, slug: str) -> UserConnector:
    """The connector with this slug for this user, disabled when not offered.

    A slug the deployment does not declare, or whose declaration was refused,
    still yields a connector to log and report on, with no definition: never
    enabled, never built, never contacted.
    """
    definition = next((d for d in connector_definitions() if d.slug == slug), None)
    if definition is not None:
        return user_connector(user, conversation_pk, definition)
    return UserConnector.for_user(
        user,
        conversation_pk,
        connector_id=slug,
        definition=None,
        opted_in=_opted_in(user, slug),
    )


def turn_connectors(user: User, conversation_pk: UUID) -> TurnConnectors:
    """Every connector of this user's turn, in declaration order.

    Blocks, like the cohort check each connector runs: callers must stay off
    the event loop.
    """
    return TurnConnectors(
        connectors=[
            user_connector(user, conversation_pk, definition)
            for definition in connector_definitions()
        ],
        conversation_pk=conversation_pk,
    )
