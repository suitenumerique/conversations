"""Unit tests for the PostHog events reported by the user viewset."""

from unittest.mock import patch

import pytest

from core.factories import UserFactory

pytestmark = pytest.mark.django_db


def _declaration(slug):
    """A minimal declaration offered to everyone."""
    return {
        "slug": slug,
        "name": slug.title(),
        "url": f"https://{slug}.example/mcp",
        "tier": "partner",
        "instructions": f"Use the {slug} tools.",
    }


@pytest.fixture(name="posthog_configured", autouse=True)
def posthog_configured_fixture(settings, declare_connectors):
    """Configure PostHog so the capture guard lets the events through, and declare connectors."""
    settings.POSTHOG_KEY = {"id": "key", "host": "https://posthog.test"}
    declare_connectors([_declaration("datagouv"), _declaration("other")])


def _patch_user(api_client, user, payload):
    """PATCH the given user as themselves, with PostHog stubbed out."""
    api_client.force_login(user)

    with patch("core.analytics.posthog") as mock_posthog:
        response = api_client.patch(
            f"/api/v1.0/users/{user.pk!s}/",
            payload,
            format="json",
        )

    assert response.status_code == 200
    return mock_posthog


def _toggles(mock_posthog):
    """The captured events and their properties, in order."""
    return [
        (call.args[0], call.kwargs["properties"]) for call in mock_posthog.capture.call_args_list
    ]


def test_enabling_a_connector_is_captured(api_client):
    """Opting into a connector reports it as enabled, for this user."""
    user = UserFactory(allowed_connectors=[])

    mock_posthog = _patch_user(api_client, user, {"allowed_connectors": ["datagouv"]})

    assert _toggles(mock_posthog) == [
        ("connector_toggled", {"connector_id": "datagouv", "enabled": True})
    ]
    assert mock_posthog.capture.call_args.kwargs["distinct_id"] == str(user.pk)


def test_disabling_a_connector_is_captured(api_client):
    """Opting back out reports it as disabled, so abandonment is measurable."""
    user = UserFactory(allowed_connectors=["datagouv"])

    mock_posthog = _patch_user(api_client, user, {"allowed_connectors": []})

    assert _toggles(mock_posthog) == [
        ("connector_toggled", {"connector_id": "datagouv", "enabled": False})
    ]


def test_each_changed_connector_is_captured(api_client):
    """One event per connector that changed, none for the one that did not."""
    user = UserFactory(allowed_connectors=["datagouv"])

    mock_posthog = _patch_user(api_client, user, {"allowed_connectors": ["other"]})

    assert _toggles(mock_posthog) == [
        ("connector_toggled", {"connector_id": "datagouv", "enabled": False}),
        ("connector_toggled", {"connector_id": "other", "enabled": True}),
    ]


def test_resending_the_same_value_is_not_captured(api_client):
    """A save that changes nothing is not a toggle."""
    user = UserFactory(allowed_connectors=["datagouv"])

    mock_posthog = _patch_user(api_client, user, {"allowed_connectors": ["datagouv"]})

    mock_posthog.capture.assert_not_called()


def test_updating_another_setting_is_not_captured(api_client):
    """Only the connector opt-in reports a connector event."""
    user = UserFactory(allow_smart_web_search=False)

    mock_posthog = _patch_user(api_client, user, {"allow_smart_web_search": True})

    mock_posthog.capture.assert_not_called()
