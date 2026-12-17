"""One user's connectors for one turn: `UserConnector` and `TurnConnectors`.

A `UserConnector` is built from a `ConnectorDefinition` and holds the gates
(configured, cohort, opt-in), the force, and what a failure owes the user.
`TurnConnectors` holds every connector of the turn. The caller (see
AIAgentService) tells them what happens and asks them what to do; they own none
of the streaming, the analytics or the agent wiring around that.
"""

from collections.abc import Collection, Iterator
from dataclasses import dataclass
from uuid import UUID

import structlog
from pydantic_ai.mcp import MCPToolset
from pydantic_ai.toolsets import AbstractToolset

from core.feature_flags.helpers import is_feature_enabled
from core.models import User

from chat.clients.schema import ContextDeps
from chat.connectors.definition import ConnectorDefinition
from chat.connectors.runtime import ConnectorToolset

# Named after the module this code came from, so log filters and alerts keyed
# on it keep matching.
logger = structlog.get_logger("chat.mcp_servers")


@dataclass
class UserConnector:  # pylint: disable=too-many-instance-attributes
    """One connector's state for one user and one turn, for any definition.

    Lives as long as the turn does, like the service that holds it: `force` is
    recorded once at the start and read by everything after it, so an instance
    is not reusable across turns.

    The booleans are read against each other, never alone — `enabled` and
    `opted_in` decide with `forced` whether the toolsets are built at all, and
    `call_failed` decides with `forced` and `unreachable` whether the turn owes
    the user a notice. That is why they live together.

    What the connector is — its endpoint, timeouts, cohort and wordings — is
    read from `definition`, None when the deployment does not configure it.
    How the user opts in is the caller's: it passes the answer as `opted_in`.
    """

    # Names the connector in events, analytics and logs, even when it is not
    # configured. Must equal `definition.slug`, which prefixes the tool names.
    connector_id: str
    conversation_pk: UUID
    definition: ConnectorDefinition | None
    enabled: bool
    opted_in: bool
    forced: bool = False
    unreachable: bool = False
    call_failed: bool = False

    @classmethod
    def for_user(  # pylint: disable=too-many-arguments
        cls,
        user: User,
        conversation_pk: UUID,
        *,
        connector_id: str,
        definition: ConnectorDefinition | None,
        opted_in: bool,
    ) -> "UserConnector":
        """The connector as it stands for this user, before the turn says anything.

        `enabled` is the pair of gates that do not depend on the turn: the
        deployment configures the connector, and the user is in its cohort.
        The user's own opt-in is not one of them — forcing the connector from the
        chat box stands in for it, so that decision belongs to the turn.

        The cohort check runs second because it may reach the analytics
        provider. It blocks, so callers must stay off the event loop.
        """
        return cls(
            connector_id=connector_id,
            conversation_pk=conversation_pk,
            definition=definition,
            enabled=definition is not None
            and (
                definition.feature_flag is None or is_feature_enabled(user, definition.feature_flag)
            ),
            opted_in=opted_in,
        )

    @property
    def _definition(self) -> ConnectorDefinition:
        """The definition, for code that only runs once the connector is enabled."""
        if self.definition is None:
            raise RuntimeError(f"Connector {self.connector_id!r} is not configured.")
        return self.definition

    @property
    def init_timeout(self) -> float | None:
        """The bound on connecting, in seconds; None for no limit or no connector."""
        return self.definition.init_timeout if self.definition else None

    @property
    def available(self) -> bool:
        """Enabled, and the user has opted in to it.

        A force stands in for the opt-in for one turn, so a forced turn uses the
        connector without being available — see `toolsets`.
        """
        return self.enabled and self.opted_in

    def force(self) -> None:
        """Record that the user demanded the connector this turn.

        A force stands in for the opt-in but never for the two gates under it:
        the deployment's configuration and the cohort still decide whether
        the connector exists for this user at all.

        A force the gates deny is silent to the user by design, so it is logged
        instead: the button is shown on the cohort flag alone, and a deployment
        that sets the flag without configuring the connector has no other symptom.
        """
        if not self.enabled:
            logger.warning(
                "connector_forced_but_not_enabled",
                connector_id=self.connector_id,
                conversation_id=self.conversation_pk,
            )
            return

        self.forced = True

    def toolsets(self) -> list[AbstractToolset[ContextDeps]]:
        """The connector's toolsets for this turn, or none.

        Available, or forced — call `force` first, since a forced turn gets the
        toolsets without the standing opt-in.
        """
        if not (self.available or self.forced):
            return []

        definition = self._definition
        return [
            ConnectorToolset(
                MCPToolset(
                    definition.url,
                    # The server may publish tools, descriptions and results; it
                    # may never append to the agent's instructions. Set
                    # explicitly rather than left to the library default: see
                    # docs/tools.md.
                    include_instructions=False,
                    # Two bounds: init_timeout covers connect and the
                    # initialize handshake, read_timeout every request of the
                    # session, the handshake and the tool listing included,
                    # not only tool calls. The library's read_timeout default is five
                    # minutes, long enough for a stalled server to cost the user
                    # their turn. None means no limit.
                    init_timeout=definition.init_timeout,
                    read_timeout=definition.read_timeout,
                ).prefixed(definition.slug),
                self.record_call_outage,
                self.instruction,
                unreachable_message=definition.unreachable_message,
            )
        ]

    def mark_connected(self, connected: bool) -> None:
        """Record what entering the toolsets found. Only meaningful once forced.

        A connector the user demanded and that we could not reach does not cost
        them the turn — it costs the answer its source, and the answer has to
        say so.
        """
        self.unreachable = not connected
        if not connected:
            logger.warning(
                "connector_forced_but_unreachable",
                connector_id=self.connector_id,
                conversation_id=self.conversation_pk,
            )

    def record_call_outage(self, tool_name: str) -> None:
        """Remember that a tool call could not reach the server.

        Handed to `ConnectorToolset` by `toolsets`, so it runs at the tool-call
        boundary rather than in the event stream: the notice itself waits for
        the tool result the model is about to be shown. Listing the tools
        failing counts too, reported with `tool_name` "list_tools".
        """
        logger.warning(
            "connector_tool_call_unreachable",
            connector_id=self.connector_id,
            tool_name=tool_name,
            conversation_id=self.conversation_pk,
        )
        self.call_failed = True

    def take_outage(self) -> bool:
        """Whether the turn now owes the user a connector-unavailable notice.

        Consumes the recorded failure, so it answers True at most once. False on
        a turn that did not force the connector, on a failure that is not an
        outage — a tool that answers with an error, or arguments the model got
        wrong, neither of which reaches `record_call_outage` — and on the
        retries that follow a failure already reported.
        """
        if not self.call_failed:
            return False
        self.call_failed = False
        if not self.forced or self.unreachable:
            return False

        self.unreachable = True
        return True

    def instruction(self) -> str:
        """What the connector's tools are for, or what a force obliges.

        Read by the connector's toolset on every model request, and by the
        agent only on a forced turn whose connection failed, when there is no
        toolset to carry it. The server's descriptions say how to use each tool
        but never when, so an available turn gets our own guidance on when to
        reach for them.

        One instruction for every outcome because it is read on every model
        request: a forced call that fails mid-run flips `unreachable`, and the
        requests that follow carry the unavailable wording instead.

        The wordings are the definition's: its own instructions, and the forced
        and unreachable ones derived from its name.
        """
        definition = self._definition
        if self.unreachable:
            return definition.unreachable_instruction
        if self.forced:
            return definition.forced_instruction
        return definition.instructions


def prefixes_overlap(slug: str, other: str) -> bool:
    """Whether two connectors could name the same tool.

    A connector's tools reach the agent as `{slug}_{tool}`, and a slug may hold
    underscores, so `data` with a tool `gouv_search` and `data_gouv` with a tool
    `search` would both publish `data_gouv_search`: one connector's call would
    silently reach the other. The tools are not known until the servers are
    connected, so the slugs themselves must never overlap — neither equal, nor
    one followed by `_` at the start of the other.
    """
    return slug == other or other.startswith(f"{slug}_") or slug.startswith(f"{other}_")


def refuse_overlapping_prefixes(slugs: Collection[str]) -> None:
    """Raise ValueError when two connectors could name the same tool (see `prefixes_overlap`)."""
    # Sorted, a slug comes before every slug it prefixes, so the message names
    # the shorter one first. Not only neighbours: `a`, `a0`, `a_b` sort that way.
    ordered = sorted(slugs)
    for index, slug in enumerate(ordered):
        for other in ordered[index + 1 :]:
            if prefixes_overlap(slug, other):
                raise ValueError(
                    f"Connectors {slug!r} and {other!r} overlap: their tool names "
                    f"could collide under the {slug + '_'!r} prefix."
                )


@dataclass
class TurnConnectors:
    """Every connector of one user's turn.

    Built afresh for each turn (see AIAgentService), like the connectors it
    holds, in the order the deployment offers them. Refuses connectors whose
    tool prefixes overlap (see `refuse_overlapping_prefixes`).
    """

    connectors: list[UserConnector]
    conversation_pk: UUID

    def __post_init__(self) -> None:
        refuse_overlapping_prefixes([connector.connector_id for connector in self.connectors])

    def __iter__(self) -> Iterator[UserConnector]:
        return iter(self.connectors)

    def get(self, slug: str) -> UserConnector | None:
        """The connector with this slug, or None when the turn has none."""
        return next((c for c in self.connectors if c.connector_id == slug), None)

    def force(self, slugs: Collection[str]) -> None:
        """Record the connectors the user demanded this turn.

        A force on a connector the turn does not hold is dropped: a force never
        widens access. It is logged, since the user is told nothing and a slug
        the client got wrong would otherwise be invisible.
        """
        for slug in slugs:
            if connector := self.get(slug):
                connector.force()
            else:
                logger.warning(
                    "connector_forced_but_undeclared",
                    connector_id=slug,
                    conversation_id=self.conversation_pk,
                )

    def forced(self) -> list[UserConnector]:
        """The connectors this turn forced and the gates allowed."""
        return [connector for connector in self.connectors if connector.forced]

    def take_outages(self) -> list[UserConnector]:
        """The connectors that now owe the user a notice, each consumed once.

        Every connector is asked, so one connector's outage never hides another's.
        """
        return [connector for connector in self.connectors if connector.take_outage()]
