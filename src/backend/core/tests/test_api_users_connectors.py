"""`allowed_connectors` on the users API: a user switches on connectors by slug."""

import pytest
from rest_framework.test import APIClient

from core import factories
from core.feature_flags.flags import FeatureToggle

pytestmark = pytest.mark.django_db


def _declaration(slug, **fields):
    """A minimal declaration."""
    return {
        "slug": slug,
        "name": slug.title(),
        "url": f"https://{slug}.example/mcp",
        "tier": "partner",
        "instructions": f"Use the {slug} tools.",
        **fields,
    }


@pytest.fixture(name="connectors", autouse=True)
def connectors_fixture(declare_connectors, feature_flags):
    """`open` is offered to everyone, `beta` only to its cohort, which is closed."""
    feature_flags.datagouv_connector = FeatureToggle.DISABLED
    declare_connectors(
        [
            _declaration("open"),
            _declaration("beta", feature_flag="datagouv_connector"),
            _declaration("old", retired=True),
        ]
    )


def _patch(user, slugs):
    """PATCH the user's `allowed_connectors` as themselves."""
    client = APIClient()
    client.force_login(user)
    return client.patch(
        f"/api/v1.0/users/{user.id!s}/", {"allowed_connectors": slugs}, format="json"
    )


def test_an_offered_connector_can_be_switched_on_once():
    """A repeated slug is stored once."""
    user = factories.UserFactory(allowed_connectors=[])

    response = _patch(user, ["open", "open"])

    assert response.status_code == 200
    user.refresh_from_db()
    assert user.allowed_connectors == ["open"]


@pytest.mark.parametrize("slug", ["beta", "unknown"], ids=["outside the cohort", "undeclared"])
def test_a_connector_not_offered_is_refused(slug):
    """Nothing is stored for a connector the user is not offered."""
    user = factories.UserFactory(allowed_connectors=[])

    response = _patch(user, ["open", slug])

    assert response.status_code == 400
    assert slug in response.json()["allowed_connectors"][0]
    user.refresh_from_db()
    assert user.allowed_connectors == []


def test_a_held_slug_is_kept_while_the_connector_is_not_offered():
    """A connector taken offline for a while keeps its opt-ins."""
    user = factories.UserFactory(allowed_connectors=["gone"])

    response = _patch(user, ["gone", "open"])

    assert response.status_code == 200
    user.refresh_from_db()
    assert user.allowed_connectors == ["gone", "open"]


def test_a_retired_slug_is_dropped_on_save():
    """The client sends back all the user holds; a retired slug is not refused, just gone."""
    user = factories.UserFactory(allowed_connectors=["old", "open"])

    response = _patch(user, ["old", "open"])

    assert response.status_code == 200
    user.refresh_from_db()
    assert user.allowed_connectors == ["open"]
