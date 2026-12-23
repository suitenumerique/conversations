"""Tests for the connector configuration view."""

import pytest
from rest_framework import status

from core.factories import UserFactory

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
    api_client, declare_connectors
):
    """The UI gets what it shows, and the cohort flag under its frontend name."""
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
