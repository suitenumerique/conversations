"""Tests for the connector configuration view."""

from unittest.mock import patch

import pytest
from rest_framework import status

from core.factories import UserFactory
from core.feature_flags.flags import FeatureToggle

pytestmark = pytest.mark.django_db

ICON = "data:image/svg+xml;base64,PHN2Zy8+"

DATAGOUV = {
    "slug": "datagouv",
    "name": "data.gouv.fr",
    "url": "https://mcp.data.gouv.fr/mcp",
    "tier": "partner",
    "instructions": "Use the data.gouv.fr tools for French open data.",
    "feature_flag": "datagouv_connector",
    "description": {"default": "French open data.", "fr": "Données publiques."},
    "icon": [ICON[:30], ICON[30:]],
}
OTHER = {
    "slug": "other",
    "name": "Other",
    "url": "https://other.example/mcp",
    "tier": "partner",
    "instructions": "Use the Other tools.",
}


def test_connector_configuration_view_unauthenticated(api_client, declare_connectors):
    """Signed-out visitors cannot read the declared connectors."""
    declare_connectors([DATAGOUV])

    response = api_client.get("/api/v1.0/connector-configuration/")

    assert response.status_code == status.HTTP_401_UNAUTHORIZED


def test_connector_configuration_view_lists_connectors_without_their_url(
    api_client, declare_connectors, feature_flags
):
    """The UI gets what it shows, and the cohort flag under its frontend name."""
    feature_flags.datagouv_connector = FeatureToggle.ENABLED
    declare_connectors([DATAGOUV, OTHER])
    api_client.force_authenticate(user=UserFactory())

    response = api_client.get("/api/v1.0/connector-configuration/")

    assert response.status_code == status.HTTP_200_OK
    assert response.json() == {
        "connectors": [
            {
                "slug": "datagouv",
                "name": "data.gouv.fr",
                "description": {"default": "French open data.", "fr": "Données publiques."},
                "icon": ICON,
                "feature_flag": "datagouv-connector",
            },
            {
                "slug": "other",
                "name": "Other",
                "description": None,
                "icon": None,
                "feature_flag": None,
            },
        ]
    }


def test_connector_configuration_view_leaves_out_a_connector_whose_flag_is_off(
    api_client, declare_connectors, feature_flags
):
    """A user never learns about a connector they cannot use."""
    feature_flags.datagouv_connector = FeatureToggle.DISABLED
    declare_connectors([DATAGOUV, OTHER])
    api_client.force_authenticate(user=UserFactory())

    response = api_client.get("/api/v1.0/connector-configuration/")

    assert [connector["slug"] for connector in response.json()["connectors"]] == ["other"]


def test_connector_configuration_view_checks_a_dynamic_flag_for_the_requesting_user(
    api_client, declare_connectors, feature_flags
):
    """Two users of one deployment get different lists: each its own cohort's."""
    feature_flags.datagouv_connector = FeatureToggle.DYNAMIC
    declare_connectors([DATAGOUV, OTHER])
    member, outsider = UserFactory(), UserFactory()

    slugs = {}
    with patch(
        "core.feature_flags.helpers.posthog.feature_enabled",
        side_effect=lambda flag, distinct_id: distinct_id == str(member.pk),
    ):
        for user in (member, outsider):
            api_client.force_authenticate(user=user)
            response = api_client.get("/api/v1.0/connector-configuration/")
            slugs[user] = [connector["slug"] for connector in response.json()["connectors"]]

    assert slugs == {member: ["datagouv", "other"], outsider: ["other"]}


def test_connector_configuration_view_leaves_out_a_refused_declaration(
    api_client, declare_connectors
):
    """A declaration the registry refuses is never offered to the UI."""
    declare_connectors([{**DATAGOUV, "icon": "/assets/connectors/datagouv.svg"}, OTHER])
    api_client.force_authenticate(user=UserFactory())

    response = api_client.get("/api/v1.0/connector-configuration/")

    assert [connector["slug"] for connector in response.json()["connectors"]] == ["other"]


def test_connector_configuration_view_with_no_connector(api_client, declare_connectors):
    """A deployment that declares none lists none."""
    declare_connectors([])
    api_client.force_authenticate(user=UserFactory())

    response = api_client.get("/api/v1.0/connector-configuration/")

    assert response.json() == {"connectors": []}
