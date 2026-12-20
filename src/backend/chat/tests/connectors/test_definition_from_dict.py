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
        {
            **DECLARATION,
            "init_timeout": 2,
            "read_timeout": 10,
            "feature_flag": "web_search",
            "description": {"en": "Other things.", "fr": "D'autres choses."},
            "icon": "/assets/connectors/other.svg",
            "retired": True,
        }
    )

    assert definition.init_timeout == 2.0
    assert definition.read_timeout == 10.0
    assert definition.feature_flag == "web_search"
    assert dict(definition.description) == {"en": "Other things.", "fr": "D'autres choses."}
    assert definition.icon == "/assets/connectors/other.svg"
    assert definition.retired is True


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


@pytest.mark.parametrize("tier", ["trusted", "user", "", None, ["partner"]])
def test_an_unknown_tier_is_refused(tier):
    """Only the tiers `Tier` knows."""
    with pytest.raises(ValueError, match="unknown tier"):
        ConnectorDefinition.from_dict({**DECLARATION, "tier": tier})


@pytest.mark.parametrize("field", ["init_timeout", "read_timeout"])
def test_a_null_timeout_is_refused(field):
    """`0` is the one way to say no limit; `null` is more likely a leftover."""
    with pytest.raises(ValueError, match=f"{field} cannot be null"):
        ConnectorDefinition.from_dict({**DECLARATION, field: None})


def test_a_null_feature_flag_means_everyone():
    """Unlike a timeout, `null` is the documented value here."""
    assert ConnectorDefinition.from_dict({**DECLARATION, "feature_flag": None}).feature_flag is None


@pytest.mark.parametrize(
    ("field", "value", "message"),
    [
        # A JSON number where a string is expected, and the reverse: the
        # mistakes a declaration adds; `test_definition.py` covers the rest.
        ("slug", 7, "Invalid connector slug"),
        ("read_timeout", "30", "read_timeout must be a number"),
    ],
)
def test_the_definition_checks_still_apply(field, value, message):
    """Values are checked by the definition itself, wrong JSON types included."""
    with pytest.raises(ValueError, match=message):
        ConnectorDefinition.from_dict({**DECLARATION, field: value})
