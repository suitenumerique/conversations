"""`ConnectorDefinition.from_dict`: one declaration, as a deployment writes it."""

import pytest

from chat.connectors.definition import ConnectorDefinition, Tier

DECLARATION = {
    "slug": "other",
    "name": "Other",
    "url": "https://mcp.other.example/mcp",
    "tier": "partner",
    "instructions": "Use the Other tools for other things.",
}


def _without(field):
    """The declaration, without `field`."""
    return {key: value for key, value in DECLARATION.items() if key != field}


def test_a_declaration_becomes_a_definition_with_default_timeouts():
    """Timeouts left out get the defaults."""
    assert ConnectorDefinition.from_dict(DECLARATION) == ConnectorDefinition(
        slug="other",
        name="Other",
        url="https://mcp.other.example/mcp",
        tier=Tier.PARTNER,
        instructions="Use the Other tools for other things.",
        init_timeout=5.0,
        read_timeout=30.0,
    )


def test_every_optional_field_reaches_the_definition():
    """Nothing declared is dropped."""
    definition = ConnectorDefinition.from_dict(
        {**DECLARATION, "init_timeout": 2, "read_timeout": 10, "feature_flag": "web_search"}
    )

    assert definition.init_timeout == 2.0
    assert definition.read_timeout == 10.0
    assert definition.feature_flag == "web_search"


def test_zero_timeouts_mean_no_limit():
    """`0` means no limit, as elsewhere in Django and in httpx."""
    definition = ConnectorDefinition.from_dict(
        {**DECLARATION, "init_timeout": 0, "read_timeout": 0}
    )

    assert definition.init_timeout is None
    assert definition.read_timeout is None


@pytest.mark.parametrize("data", [["other"], "other", None])
def test_a_declaration_must_be_an_object(data):
    """Anything but a JSON object is refused."""
    with pytest.raises(ValueError, match="must be an object"):
        ConnectorDefinition.from_dict(data)


def test_unknown_fields_are_refused():
    """A typo is never dropped: `feature_flags` would silently open the connector to all."""
    with pytest.raises(ValueError, match="unknown fields: feature_flags"):
        ConnectorDefinition.from_dict({**DECLARATION, "feature_flags": "web_search"})


@pytest.mark.parametrize("field", ["slug", "name", "url", "tier", "instructions"])
def test_required_fields_are_required(field):
    """`tier` included: how far a connector is trusted is never a default."""
    with pytest.raises(ValueError, match=f"missing: {field}"):
        ConnectorDefinition.from_dict(_without(field))


@pytest.mark.parametrize("tier", ["trusted", "", None, ["partner"]])
def test_an_unknown_tier_is_refused(tier):
    """Only the tiers `Tier` knows."""
    with pytest.raises(ValueError, match="unknown tier"):
        ConnectorDefinition.from_dict({**DECLARATION, "tier": tier})


@pytest.mark.parametrize("slug", ["Other", "1other", "other-mcp", "o" * 21, "", 7])
def test_bad_slugs_are_refused(slug):
    """The slug is a tool-name prefix: short, lowercase, safe."""
    with pytest.raises(ValueError, match="Invalid connector slug"):
        ConnectorDefinition.from_dict({**DECLARATION, "slug": slug})


@pytest.mark.parametrize(
    ("field", "value", "message"),
    [
        ("url", "mcp.other.example/mcp", "malformed URL"),
        ("init_timeout", -1, "init_timeout"),
        ("read_timeout", "30", "read_timeout"),
        ("name", " ", "needs a name"),
        ("instructions", "", "needs instructions"),
    ],
)
def test_bad_values_are_refused(field, value, message):
    """Each value is checked as the definition itself checks it."""
    with pytest.raises(ValueError, match=message):
        ConnectorDefinition.from_dict({**DECLARATION, field: value})
