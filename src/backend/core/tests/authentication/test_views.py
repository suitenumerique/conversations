"""Unit tests for the authentication callback view."""

from urllib.parse import parse_qs, urlparse

from django.http import HttpResponseRedirect
from django.test import Client
from django.test.utils import override_settings

import pytest

from core.authentication import views
from core.authentication.backends import OIDCRoleAccessDenied
from core.authentication.views import OIDCAuthenticationCallbackView

pytestmark = pytest.mark.django_db

LOGOUT_URL = "/api/v1.0/logout/"
CSRF_TOKEN = "a" * 32


@override_settings(LOGIN_REDIRECT_URL_FAILURE="https://example.com")
def test_callback_redirects_denied_user_to_unauthorized_page(rf, monkeypatch):
    """A role-denied user is redirected to the frontend access-denied page.

    The target must keep its trailing slash: the frontend is a Next.js static
    export with trailingSlash=true, so /unauthorized/ is the canonical URL. A
    bare /unauthorized would make the frontend nginx issue a directory redirect
    that leaks its internal port and breaks behind the TLS ingress.
    """

    def raise_denied(self, request):  # pylint: disable=unused-argument
        raise OIDCRoleAccessDenied("denied")

    monkeypatch.setattr(views.LaSuiteOIDCAuthenticationCallbackView, "get", raise_denied)

    view = OIDCAuthenticationCallbackView()
    request = rf.get("/oidc/callback/")
    request.session = {}
    view.request = request

    response = view.get(request)

    assert isinstance(response, HttpResponseRedirect)
    assert response.status_code == 302
    assert response.url == "https://example.com/unauthorized/"


@override_settings(LOGIN_REDIRECT_URL_FAILURE="https://example.com")
def test_callback_sets_csrf_cookie_for_denied_user(monkeypatch):
    """A denied user gets a CSRF cookie, so the access-denied page can POST logout."""

    def raise_denied(self, request):  # pylint: disable=unused-argument
        raise OIDCRoleAccessDenied("denied")

    monkeypatch.setattr(views.LaSuiteOIDCAuthenticationCallbackView, "get", raise_denied)

    response = Client().get("/api/v1.0/callback/")

    assert response.status_code == 302
    assert response.url == "https://example.com/unauthorized/"
    assert response.cookies["csrftoken"].value


def _denied_client():
    """Return a CSRF-enforcing client for a denied user: ID token, no Django login."""
    client = Client(enforce_csrf_checks=True)
    client.cookies["csrftoken"] = CSRF_TOKEN
    session = client.session
    session["oidc_id_token"] = "denied-user-id-token"
    session.save()
    return client


@override_settings(
    OIDC_OP_LOGOUT_ENDPOINT="https://idp.example.com/session/end",
    LOGOUT_REDIRECT_URL="https://example.com/",
)
def test_logout_sends_denied_user_to_identity_provider():
    """A denied user (ID token in session, no Django login) is logged out at the IdP.

    Without this, the IdP session stays open and signing in again silently
    reuses the denied account.
    """
    response = _denied_client().post(LOGOUT_URL, {"csrfmiddlewaretoken": CSRF_TOKEN})

    assert response.status_code == 302
    assert response.url.startswith("https://idp.example.com/session/end?")
    assert "id_token_hint=denied-user-id-token" in response.url
    assert "post_logout_redirect_uri=" in response.url


@override_settings(
    OIDC_OP_LOGOUT_ENDPOINT="https://idp.example.com/session/end",
    LOGOUT_REDIRECT_URL="https://example.com/",
)
def test_logout_without_id_token_redirects_to_logout_url():
    """An anonymous user without ID token is simply redirected, as before."""
    client = Client(enforce_csrf_checks=True)
    client.cookies["csrftoken"] = CSRF_TOKEN

    response = client.post(LOGOUT_URL, {"csrfmiddlewaretoken": CSRF_TOKEN})

    assert response.status_code == 302
    assert response.url == "https://example.com/"


@override_settings(
    OIDC_OP_LOGOUT_ENDPOINT="https://idp.example.com/session/end",
    LOGOUT_REDIRECT_URL="https://example.com/",
)
def test_logout_callback_flushes_denied_user_session():
    """Back from the IdP with the logout state, a denied user's session is cleared."""
    client = _denied_client()
    logout_response = client.post(LOGOUT_URL, {"csrfmiddlewaretoken": CSRF_TOKEN})
    state = parse_qs(urlparse(logout_response.url).query)["state"][0]

    response = client.get(f"/api/v1.0/logout-callback/?state={state}")

    assert response.status_code == 302
    assert response.url == "https://example.com/"
    assert "oidc_id_token" not in client.session


@pytest.mark.parametrize("query", ["", "?state=unknown"])
@override_settings(LOGOUT_REDIRECT_URL="https://example.com/")
def test_logout_callback_keeps_session_without_valid_state(client, query):
    """A callback with a missing or unknown state keeps an outstanding login state."""
    session = client.session
    session["oidc_states"] = {"pending-login-state": {"nonce": "n"}}
    session.save()

    response = client.get(f"/api/v1.0/logout-callback/{query}")

    assert response.status_code == 302
    assert response.url == "https://example.com/"
    assert "pending-login-state" in client.session["oidc_states"]
