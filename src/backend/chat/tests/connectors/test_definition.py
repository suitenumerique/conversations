"""`ConnectorDefinition`: a connector described as an immutable, validated value (#1008)."""

import math

import pytest

from chat.connectors.definition import ConnectorDefinition, Tier


def _definition(**overrides):
    """A valid definition, with `overrides` applied."""
    fields = {
        "slug": "example",
        "name": "Example",
        "url": "https://mcp.example.org/mcp",
        "tier": Tier.PARTNER,
        "instructions": "Use the Example tools for examples.",
        **overrides,
    }
    return ConnectorDefinition(**fields)


# -- Tier


def test_tier_is_required():
    """How far a connector is trusted is never left to a default."""
    with pytest.raises(TypeError):
        ConnectorDefinition(  # pylint: disable=missing-kwoa
            slug="example",
            name="Example",
            url="https://mcp.example.org/mcp",
            instructions="x",
        )


@pytest.mark.parametrize("tier", ["partner", None])
def test_an_unknown_tier_is_refused(tier):
    """Only `Tier` members are tiers, not their spelling."""
    with pytest.raises(ValueError, match="unknown tier"):
        _definition(tier=tier)


# -- Slug


@pytest.mark.parametrize("slug", ["datagouv", "geo_context", "a" * 20])
def test_good_slugs_are_accepted(slug):
    """Short, lowercase, safe as a tool-name prefix."""
    assert _definition(slug=slug).slug == slug


@pytest.mark.parametrize(
    "slug", ["", "DataGouv", "data-gouv", "2grist", "a" * 21, "datagouv\n", None]
)
def test_bad_slugs_are_refused(slug):
    """Anything a tool name, an event or a log filter could trip on."""
    with pytest.raises(ValueError, match="Invalid connector slug"):
        _definition(slug=slug)


# -- URL


@pytest.mark.parametrize(
    "url",
    [
        "https://mcp.data.gouv.fr/mcp",
        "http://host.docker.internal:3100/mcp",
        "http://localhost:8000/mcp",
        "http://mcp_server:8000/mcp",
        "http://127.0.0.1:3100/mcp",
        "http://[::1]:3100/mcp",
        "https://[2001:db8::1]/mcp",
        "https://mcp.example.org./mcp",
    ],
)
def test_good_urls_are_accepted(url):
    """Absolute http(s) URLs to a host name or an IP address, with a port or not."""
    assert _definition(url=url).url == url


@pytest.mark.parametrize(
    "url",
    [
        "mcp.data.gouv.fr/mcp",
        "file:///etc/passwd",
        "https:///mcp",
        "https://mcp.example.org:99999/mcp",
        " https://mcp.example.org/mcp",
        "https://mcp.example.org/mcp\n",
        "https://mcp.exa\tmple.org/mcp",
        "https://mcp.example.org/m\rcp",
        "https://mcp.example.org/m cp",
        "https://mcp.exa|mple.org/mcp",
        "https://mcp.exa%41mple.org/mcp",
        "https://-mcp.example.org/mcp",
        "https://mcp..example.org/mcp",
        "https://user@/mcp",
        "https://999.1.1.1/mcp",
        "https://[::zz]/mcp",
        "https://ex\u00e4mple.org/mcp",
        None,
    ],
)
def test_malformed_urls_are_refused(url):
    """Schemeless, non-http, hostless, bad host, bad port, padded, with whitespace or missing.

    `urlsplit` drops tabs and newlines, so they must be refused before parsing.
    """
    with pytest.raises(ValueError, match="malformed URL"):
        _definition(url=url)


# -- Timeouts


@pytest.mark.parametrize("field", ["init_timeout", "read_timeout"])
@pytest.mark.parametrize("value", [-1, math.inf, math.nan, True, "10"])
def test_bad_timeouts_are_refused(field, value):
    """A timeout is a finite number of seconds; `True` is a typo, not one second."""
    with pytest.raises(ValueError, match=field):
        _definition(**{field: value})


@pytest.mark.parametrize("field", ["init_timeout", "read_timeout"])
def test_zero_means_no_limit(field):
    """`0`, as in the settings, is stored as None: no limit."""
    assert getattr(_definition(**{field: 0}), field) is None


# -- Other fields


@pytest.mark.parametrize("field", ["name", "instructions"])
@pytest.mark.parametrize("value", ["   ", None])
def test_name_and_instructions_cannot_be_blank(field, value):
    """The model and the user read both."""
    with pytest.raises(ValueError, match="needs"):
        _definition(**{field: value})


def test_a_blank_feature_flag_is_refused():
    """An empty flag name would read as no flag at all."""
    with pytest.raises(ValueError, match="feature_flag"):
        _definition(feature_flag="")


# -- Description and icon


def test_a_description_is_held_read_only():
    """One text per language code, never changed after it is built."""
    definition = _definition(description={"en": "Search things.", "fr-fr": "Chercher."})

    assert dict(definition.description) == {"en": "Search things.", "fr-fr": "Chercher."}
    with pytest.raises(TypeError):
        definition.description["en"] = "Other"


@pytest.mark.parametrize(
    "description",
    [
        {},
        {"en": ""},
        {"en": "   "},
        {"english": "Search."},
        {"EN": "Search."},
        "Search.",
        ["Search."],
    ],
)
def test_bad_descriptions_are_refused(description):
    """A description maps language codes to non-empty texts."""
    with pytest.raises(ValueError, match="description"):
        _definition(description=description)


@pytest.mark.parametrize(
    "icon", ["/assets/connectors/example.svg", "https://cdn.example.org/example.svg"]
)
def test_good_icons_are_accepted(icon):
    """A local path, or an http(s) URL."""
    assert _definition(icon=icon).icon == icon


@pytest.mark.parametrize(
    "icon",
    ["", "javascript:alert(1)", "data:image/svg+xml,<svg/>", "//evil.example/x.svg", "/a b.svg"],
)
def test_bad_icons_are_refused(icon):
    """No other scheme, and no protocol-relative URL the browser would fetch elsewhere."""
    with pytest.raises(ValueError, match="icon"):
        _definition(icon=icon)


# -- Retired


def test_a_connector_is_not_retired_by_default():
    """Only an explicit `true` retires it."""
    assert _definition().retired is False
    assert _definition(retired=True).retired is True


@pytest.mark.parametrize("retired", [None, 1, "true", "yes"])
def test_retired_must_be_a_boolean(retired):
    """A truthy typo never retires a connector, nor keeps one by mistake."""
    with pytest.raises(ValueError, match="retired"):
        _definition(retired=retired)


# -- Wordings


def test_wordings_are_derived_from_the_name():
    """Forced and unreachable wordings name the connector as the user reads it."""
    definition = _definition(name="IGN GeoContext")

    assert definition.forced_instruction == (
        "You must use the IGN GeoContext tools before answering the user request."
    )
    assert definition.unreachable_instruction == (
        "IGN GeoContext could not be reached for this request. Answer from your own "
        "knowledge or other tools, and tell the user you could not consult IGN GeoContext."
    )
    assert definition.unreachable_message == (
        "IGN GeoContext could not be reached. Do not call its tools again for this request."
    )
