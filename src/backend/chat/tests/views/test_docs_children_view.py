"""Tests for GET /api/v1.0/docs/<document_id>/children/."""

import uuid

import httpx
import pytest
import respx
from rest_framework import status

from core.factories import UserFactory
from core.feature_flags.flags import FeatureToggle
from core.models import DocsSubpagesSettings

pytestmark = [pytest.mark.django_db, pytest.mark.usefixtures("clear_cache")]

DOCUMENT_ID = uuid.UUID("0b8f1e9a-3c5d-4e2f-9a1b-7c6d5e4f3a21")
CHILDREN_URL = f"http://docs.example.com/external_api/v1.0/documents/{DOCUMENT_ID}/children/"
VIEW_URL = f"/api/v1.0/docs/{DOCUMENT_ID}/children/"


@pytest.fixture(name="user_client")
def user_client_fixture(api_client, settings):
    """An API client logged in with an OIDC access token in its session."""
    settings.DOCS_BASE_URL = "http://docs.example.com/"
    api_client.force_login(UserFactory())
    session = api_client.session
    session["oidc_access_token"] = "user-token"
    session.save()
    return api_client


def test_children_view_flag_off_404(user_client, feature_flags):
    """Without the docs_subpages flag the endpoint does not exist."""
    feature_flags.docs_subpages = FeatureToggle.DISABLED

    assert user_client.get(VIEW_URL).status_code == status.HTTP_404_NOT_FOUND


def test_children_view_requires_authentication(api_client):
    """Anonymous requests are refused."""
    assert api_client.get(VIEW_URL).status_code == status.HTTP_401_UNAUTHORIZED


@respx.mock
def test_children_view_proxies_as_user(user_client):
    """Docs is called with the user's token and a clamped page size; the contract is returned."""
    child_id = uuid.uuid4()
    route = respx.get(CHILDREN_URL, params={"page": "2", "page_size": "200"}).mock(
        return_value=httpx.Response(
            200,
            json={
                "count": 12,
                "next": None,
                "results": [
                    {
                        "id": str(child_id),
                        "title": "Onboarding",
                        "numchild": 3,
                        "depth": 2,
                        "excerpt": "",
                        "updated_at": "2026-11-02T10:00:00Z",
                    }
                ],
            },
        )
    )

    response = user_client.get(VIEW_URL, {"page": 2, "page_size": 1000})

    assert response.status_code == status.HTTP_200_OK
    assert route.calls[0].request.headers["Authorization"] == "Bearer user-token"
    assert response.json() == {
        "count": 12,
        "next_page": None,
        "results": [
            {
                "id": str(child_id),
                "title": "Onboarding",
                "numchild": 3,
                "depth": 2,
                "excerpt": "",
                "updated_at": "2026-11-02T10:00:00Z",
            }
        ],
    }


@respx.mock
def test_children_view_rate_limited_429(user_client):
    """Once the user's bucket is empty, the view answers 429 at once without calling Docs."""
    DocsSubpagesSettings.objects.update_or_create(defaults={"docs_requests_per_minute": 1})
    route = respx.get(CHILDREN_URL).mock(
        return_value=httpx.Response(200, json={"count": 0, "next": None, "results": []})
    )

    assert user_client.get(VIEW_URL).status_code == status.HTTP_200_OK
    response = user_client.get(VIEW_URL)

    assert response.status_code == status.HTTP_429_TOO_MANY_REQUESTS
    body = response.json()
    assert body["reason"] == "rate_limited"
    assert 0 < body["retry_after"] <= 60
    assert response["Retry-After"] == str(body["retry_after"])
    assert route.call_count == 1


@respx.mock
@pytest.mark.parametrize(
    ("docs_response", "expected_status", "expected_body"),
    [
        (httpx.Response(401), 401, {"reason": "unauthenticated"}),
        (httpx.Response(403), 403, {"reason": "forbidden"}),
        (httpx.Response(404), 404, {"reason": "not_found"}),
        (httpx.Response(503), 502, {"reason": "unavailable"}),
        (
            httpx.Response(429, headers={"Retry-After": "12"}),
            429,
            {"reason": "rate_limited", "retry_after": 12},
        ),
    ],
)
def test_children_view_maps_docs_errors(user_client, docs_response, expected_status, expected_body):
    """Each Docs failure maps to the contract's status and reason."""
    respx.get(CHILDREN_URL).mock(return_value=docs_response)

    response = user_client.get(VIEW_URL)

    assert response.status_code == expected_status
    assert response.json() == expected_body


def test_children_view_without_oidc_token_is_401(api_client, settings):
    """A user signed in without a Docs token is unauthenticated for Docs."""
    settings.DOCS_BASE_URL = "http://docs.example.com/"
    api_client.force_login(UserFactory())

    response = api_client.get(VIEW_URL)

    assert response.status_code == status.HTTP_401_UNAUTHORIZED
    assert response.json() == {"reason": "unauthenticated"}
