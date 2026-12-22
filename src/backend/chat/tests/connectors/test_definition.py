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


# A one-pixel PNG, small enough to read in a test.
PNG_ICON = (
    "data:image/png;base64,iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNk"
    "YAAAAAYAAjCB0C8AAAAASUVORK5CYII="
)


def test_a_description_is_held_read_only():
    """A default text and one per language code, never changed after it is built."""
    definition = _definition(description={"default": "Search things.", "fr": "Chercher."})

    assert dict(definition.description) == {"default": "Search things.", "fr": "Chercher."}
    with pytest.raises(TypeError):
        definition.description["default"] = "Other"


def test_a_description_may_give_the_default_text_alone():
    """Every language then falls back to it."""
    definition = _definition(description={"default": "Search things."})

    assert dict(definition.description) == {"default": "Search things."}


@pytest.mark.parametrize(
    "description",
    [
        {},
        {"en": "Search.", "fr": "Chercher."},
        {"default": ""},
        {"default": "   "},
        {"default": "Search.", "fr": ""},
        {"default": "Search.", "english": "Search."},
        {"default": "Search.", "EN": "Search."},
        {"default": "Search.", "fr-fr": "Chercher."},
        {"DEFAULT": "Search."},
        "Search.",
        ["Search."],
    ],
)
def test_bad_descriptions_are_refused(description):
    """A description gives a non-empty default text, then any per-language ones."""
    with pytest.raises(ValueError, match="description"):
        _definition(description=description)


@pytest.mark.parametrize(
    "icon",
    [
        PNG_ICON,
        "data:image/svg+xml;base64,PHN2Zy8+",
        "data:image/jpeg;base64,/9j/",
        "data:image/webp;base64,UklGRg==",
        "data:image/gif;base64,R0lGODlh",
    ],
)
def test_base64_data_uris_are_accepted_as_icons(icon):
    """An image embedded in the declaration, like a model's icon."""
    assert _definition(icon=icon).icon == icon


def test_an_icon_split_into_strings_is_joined():
    """A long data URI may be written over several lines, as in the LLM configuration."""
    assert _definition(icon=[PNG_ICON[:40], PNG_ICON[40:]]).icon == PNG_ICON


@pytest.mark.parametrize(
    "icon",
    [
        "",
        [],
        ["data:image/png;base64,", 1],
        "/assets/connectors/example.svg",
        "https://cdn.example.org/example.svg",
        "javascript:alert(1)",
        "data:image/svg+xml,<svg/>",
        "data:text/html;base64,PHN2Zy8+",
        "data:image/png;base64,",
        "data:image/png;base64,abc",
        "data:image/png;base64,PHN2 Zy8+",
        "data:image/png;base64,PHN2Zy8+\n",
    ],
)
def test_bad_icons_are_refused(icon):
    """Nothing but a base64 image: no path or URL to fetch, no other type, no bad padding."""
    with pytest.raises(ValueError, match="icon"):
        _definition(icon=icon)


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
