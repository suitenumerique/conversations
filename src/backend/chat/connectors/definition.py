"""What a connector is, as data: `ConnectorDefinition`.

A definition describes one remote MCP server — who it is, where it is, how far
we trust it, which cohort may use it and what the model is told about it — and
nothing else. It holds no per-turn state, no secret and does no I/O, so it can
be built from any source (the data.gouv settings today) and shared freely.
"""

import enum
import ipaddress
import math
import re
from dataclasses import dataclass
from typing import Any
from urllib.parse import urlsplit

# Tool names, events and analytics are keyed on the slug, so it stays short,
# lowercase and safe to use as a tool-name prefix.
SLUG_PATTERN = re.compile(r"^[a-z][a-z0-9_]{0,19}$")

# One label of a host name: letters, digits, hyphens and, for container service
# names such as `mcp_server`, underscores; never starting or ending with a hyphen.
# `urlsplit` lowercases the host and does not check its syntax.
HOST_LABEL_PATTERN = re.compile(r"[a-z0-9_]([a-z0-9_-]{0,61}[a-z0-9_])?")


def _is_valid_host(host: str) -> bool:
    """An IP address, or an ASCII host name (`localhost`, `mcp.data.gouv.fr`)."""
    try:
        ipaddress.ip_address(host)
    except ValueError:
        pass
    else:
        return True
    name = host.removesuffix(".")  # a fully qualified name may end with a dot
    labels = name.split(".")
    return (
        len(name) <= 253
        and all(HOST_LABEL_PATTERN.fullmatch(label) for label in labels)
        # An all-numeric last label is a mistyped IPv4 address, not a name.
        and not labels[-1].isdigit()
    )


class Tier(enum.StrEnum):
    """How far we trust a connector's operator, not how public its data is."""

    # Same operator, hosting and identity provider as this instance.
    INTERNAL = "internal"
    # A public body or contracted vendor outside our infrastructure.
    PARTNER = "partner"
    # Declared by an end user; nobody reviewed it.
    USER = "user"


def _timeout(slug: str, name: str, value: Any) -> float | None:
    """A timeout in seconds, or None for no limit, which `0` also means."""
    if value is None:
        return None
    # bool is an int: `True` is a typo, not one second.
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError(f"Connector {slug!r}: {name} must be a number of seconds, not {value!r}.")
    if not math.isfinite(value) or value < 0:
        raise ValueError(
            f"Connector {slug!r}: {name} must be a finite number of seconds, "
            f"or 0 for no limit, not {value!r}."
        )
    return float(value) or None


@dataclass(frozen=True, kw_only=True)
class ConnectorDefinition:  # pylint: disable=too-many-instance-attributes
    """One connector, as an immutable, validated value.

    Built from its source and read, never written, by the code that uses it.
    """

    # Identity: `slug` names the connector in code, events and tool prefixes;
    # `name` is how the user and the model read it.
    slug: str
    name: str
    # The MCP endpoint, over HTTP(S).
    url: str
    # Required: how far a connector is trusted is never left to a default.
    tier: Tier
    # When the model should reach for the connector's tools. Written by us,
    # never taken from the server, whose descriptions say how but never when.
    instructions: str
    # Seconds; None means no limit (`0` is accepted and stored as None).
    # `init_timeout` bounds connecting and the initialize handshake,
    # `read_timeout` each tool call afterwards.
    init_timeout: float | None = None
    read_timeout: float | None = None
    # The `FEATURE_FLAGS` field gating the connector to a cohort, or None for
    # everyone the deployment serves.
    feature_flag: str | None = None

    def __post_init__(self):
        """Refuse a definition the rest of the code could not use safely."""
        if not isinstance(self.slug, str) or not SLUG_PATTERN.fullmatch(self.slug):
            raise ValueError(
                f"Invalid connector slug {self.slug!r}: expected {SLUG_PATTERN.pattern}."
            )
        if not isinstance(self.name, str) or not self.name.strip():
            raise ValueError(f"Connector {self.slug!r} needs a name.")
        self._check_url()
        if not isinstance(self.tier, Tier):
            raise ValueError(f"Connector {self.slug!r} has an unknown tier {self.tier!r}.")
        if not isinstance(self.instructions, str) or not self.instructions.strip():
            raise ValueError(f"Connector {self.slug!r} needs instructions for the model.")
        if self.feature_flag is not None and (
            not isinstance(self.feature_flag, str) or not self.feature_flag
        ):
            raise ValueError(
                f"Connector {self.slug!r}: feature_flag must be a flag name or None, "
                f"not {self.feature_flag!r}."
            )
        # Frozen: normalising `0` to None goes through object.__setattr__.
        for name in ("init_timeout", "read_timeout"):
            object.__setattr__(self, name, _timeout(self.slug, name, getattr(self, name)))

    def _check_url(self):
        """An absolute HTTP(S) URL with a host, and nothing a parser could misread."""
        url = self.url
        # `urlsplit` silently drops tabs and newlines, so any whitespace or control
        # character is refused before parsing, not just a space.
        if (
            not isinstance(url, str)
            or not url
            or any(char.isspace() or not char.isprintable() for char in url)
        ):
            raise ValueError(f"Connector {self.slug!r} has a malformed URL {url!r}.")
        try:
            parts = urlsplit(url)
            _ = parts.port  # raises on a non-numeric or out-of-range port
        except ValueError as error:
            raise ValueError(f"Connector {self.slug!r} has a malformed URL {url!r}.") from error
        if parts.scheme not in ("http", "https") or not parts.hostname:
            raise ValueError(
                f"Connector {self.slug!r} has a malformed URL {url!r}: "
                "expected an absolute http(s) URL."
            )
        if not _is_valid_host(parts.hostname):
            raise ValueError(
                f"Connector {self.slug!r} has a malformed URL {url!r}: "
                f"invalid host {parts.hostname!r}."
            )

    @property
    def unreachable_message(self) -> str:
        """What the model is shown in place of a tool result the server never gave."""
        return f"{self.name} could not be reached. Do not call its tools again for this request."

    @property
    def forced_instruction(self) -> str:
        """What the model is told when the user demanded the connector this turn."""
        return f"You must use the {self.name} tools before answering the user request."

    @property
    def unreachable_instruction(self) -> str:
        """What the model is told when a forced connector could not be used."""
        return (
            f"{self.name} could not be reached for this request. Answer from your "
            "own knowledge or other tools, and tell the user you could not "
            f"consult {self.name}."
        )
