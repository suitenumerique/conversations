"""What a connector is, as data: `ConnectorDefinition`.

A definition describes one remote MCP server — who it is, where it is, how far
we trust it, which cohort may use it and what the model is told about it — and
nothing else. It holds no per-turn state, no secret and does no I/O, so it can
be built from any source (a connectors file declaration, see `from_dict`) and
shared freely.
"""

import base64
import binascii
import enum
import ipaddress
import math
import re
from dataclasses import dataclass, field
from types import MappingProxyType
from typing import Any
from urllib.parse import urlsplit

# Tool names, events and analytics are keyed on the slug, so it stays short,
# lowercase and safe to use as a tool-name prefix.
SLUG_PATTERN = re.compile(r"^[a-z][a-z0-9_]{0,19}$")

# One label of a host name: letters, digits, hyphens and, for container service
# names such as `mcp_server`, underscores; never starting or ending with a hyphen.
# `urlsplit` lowercases the host and does not check its syntax.
HOST_LABEL_PATTERN = re.compile(r"[a-z0-9_]([a-z0-9_-]{0,61}[a-z0-9_])?")

# A language code as the frontend names it: `en`, or a regional `fr-fr`.
LANGUAGE_CODE_PATTERN = re.compile(r"^[a-z]{2}(-[a-z]{2})?$")

# The description key every other language falls back to, as in the theme footer.
DEFAULT_DESCRIPTION_KEY = "default"

# An icon is embedded in the declaration as a base64 data URI, like a model's in
# the LLM configuration: nothing for the frontend to serve, nothing for the
# browser to fetch from another host.
ICON_PATTERN = re.compile(
    r"data:image/(?:png|jpeg|gif|webp|svg\+xml);base64,(?P<data>[A-Za-z0-9+/]+={0,2})"
)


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
    # Nobody reviewed it, e.g. a server declared by an end user.
    UNTRUSTED = "untrusted"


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


# Applied when a timeout is left out. The MCP client's own read timeout is
# five minutes, long enough for a stalled server to cost a turn.
DEFAULT_INIT_TIMEOUT = 5.0
DEFAULT_READ_TIMEOUT = 30.0

# The fields a declaration must give, and those it may.
REQUIRED_FIELDS = ("slug", "name", "url", "tier", "instructions")
OPTIONAL_FIELDS = ("init_timeout", "read_timeout", "feature_flag", "description", "icon")


def _is_description(description: Any) -> bool:
    """A `default` text and any per-language texts, none of them empty."""
    return (
        isinstance(description, (dict, MappingProxyType))
        and DEFAULT_DESCRIPTION_KEY in description
        and all(
            isinstance(key, str)
            and (key == DEFAULT_DESCRIPTION_KEY or LANGUAGE_CODE_PATTERN.fullmatch(key))
            and isinstance(text, str)
            and text.strip()
            for key, text in description.items()
        )
    )


def _icon(icon: Any) -> str | None:
    """The icon as one data URI, or None when it is not one.

    A long URI may be split into a list of strings, joined as they are, as the
    LLM configuration allows for a model's icon.
    """
    if isinstance(icon, list) and icon and all(isinstance(part, str) for part in icon):
        icon = "".join(icon)
    if not isinstance(icon, str):
        return None
    match = ICON_PATTERN.fullmatch(icon)
    if match is None:
        return None
    try:
        base64.b64decode(match["data"], validate=True)
    except binascii.Error:
        return None
    return icon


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
    # Seconds; `0` means no limit and is stored as None.
    # `init_timeout` bounds connecting and the initialize handshake,
    # `read_timeout` each tool call afterwards.
    init_timeout: float | None = DEFAULT_INIT_TIMEOUT
    read_timeout: float | None = DEFAULT_READ_TIMEOUT
    # The `FEATURE_FLAGS` field gating the connector to a cohort, or None for
    # everyone the deployment serves.
    feature_flag: str | None = None
    # Shown to the user, never to the model: one text per language code, and
    # the `default` text the other languages fall back to.
    description: MappingProxyType | None = field(default=None, hash=False)
    # A base64 `data:image/...` URI; declared whole or as a list of strings.
    icon: str | None = None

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
        if self.description is not None:
            if not _is_description(self.description):
                raise ValueError(
                    f"Connector {self.slug!r}: description must give a non-empty "
                    f"{DEFAULT_DESCRIPTION_KEY!r} text, and may give one per language "
                    "code (en, fr-fr...)."
                )
            object.__setattr__(self, "description", MappingProxyType(dict(self.description)))
        if self.icon is not None:
            icon = _icon(self.icon)
            if icon is None:
                raise ValueError(
                    f"Connector {self.slug!r}: icon must be a base64 data URI "
                    "(data:image/png;base64,... or svg+xml, jpeg, gif, webp), "
                    "whole or split into a list of strings."
                )
            object.__setattr__(self, "icon", icon)

    @classmethod
    def from_dict(cls, data: Any) -> "ConnectorDefinition":
        """A definition from one declaration, as a deployment writes it.

        Raises ValueError on anything it cannot use as written: an unknown or
        missing field, an unknown tier, a `null` timeout, or any value
        `__post_init__` refuses. Nothing is guessed or dropped, so a typo never
        yields a connector with weaker settings than the ones intended.
        Timeouts left out get the defaults; `0`, never `null`, means no limit.
        """
        if not isinstance(data, dict):
            raise ValueError(f"A connector declaration must be an object, not {data!r}.")
        label = repr(data.get("slug", "?"))
        unknown = sorted(set(data) - set(REQUIRED_FIELDS) - set(OPTIONAL_FIELDS))
        if unknown:
            raise ValueError(f"Connector {label} has unknown fields: {', '.join(unknown)}.")
        missing = [name for name in REQUIRED_FIELDS if name not in data]
        if missing:
            raise ValueError(f"Connector {label} is missing: {', '.join(missing)}.")
        try:
            tier = Tier(data["tier"])
        except ValueError as error:
            raise ValueError(
                f"Connector {label} has an unknown tier {data['tier']!r}: "
                f"expected one of {', '.join(Tier)}."
            ) from error
        for name in ("init_timeout", "read_timeout"):
            if name in data and data[name] is None:
                raise ValueError(f"Connector {label}: {name} cannot be null; use 0 for no limit.")
        # Every key is a known field by now; those left out get the field defaults.
        return cls(**{**data, "tier": tier})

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
