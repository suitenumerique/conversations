"""Tests for the OIDC logout endpoint: POST-only, CSRF-protected."""

from django.test import Client

import pytest

from core.factories import UserFactory

pytestmark = pytest.mark.django_db

LOGOUT_URL = "/api/v1.0/logout/"
IDP_LOGOUT_ENDPOINT = "http://oidc.test/logout"
LOGOUT_REDIRECT_URL = "http://frontend.test/"
CSRF_TOKEN = "a" * 32


def _logged_in_client(user):
    """Return a CSRF-enforcing client with a logged-in user and a stored ID token."""
    client = Client(enforce_csrf_checks=True)
    client.force_login(user)
    session = client.session
    session["oidc_id_token"] = "test-id-token"
    session.save()
    return client


def test_logout_get_is_refused_and_keeps_the_session():
    """A GET (e.g. a cross-site link) must not log the user out."""
    user = UserFactory()
    client = _logged_in_client(user)

    response = client.get(LOGOUT_URL)

    assert response.status_code == 405
    assert client.get("/api/v1.0/users/me/").status_code == 200


def test_logout_post_without_csrf_token_is_refused():
    """A cross-site POST has no CSRF token and must be rejected."""
    user = UserFactory()
    client = _logged_in_client(user)

    response = client.post(LOGOUT_URL)

    assert response.status_code == 403
    assert client.get("/api/v1.0/users/me/").status_code == 200


def test_logout_post_with_csrf_token_starts_idp_logout(settings):
    """A same-site POST with the CSRF token redirects to the IdP logout endpoint."""
    settings.OIDC_OP_LOGOUT_ENDPOINT = IDP_LOGOUT_ENDPOINT
    user = UserFactory()
    client = _logged_in_client(user)
    # The frontend reads the csrftoken cookie and echoes it in the form.
    client.cookies.load({"csrftoken": CSRF_TOKEN})

    response = client.post(LOGOUT_URL, {"csrfmiddlewaretoken": CSRF_TOKEN})

    assert response.status_code == 302
    assert response["Location"].startswith(f"{IDP_LOGOUT_ENDPOINT}?")


def test_logout_post_with_expired_session_redirects_to_logout_redirect_url(settings):
    """A POST from a user whose session already expired lands on the redirect URL."""
    settings.LOGOUT_REDIRECT_URL = LOGOUT_REDIRECT_URL
    client = Client(enforce_csrf_checks=True)
    client.cookies.load({"csrftoken": CSRF_TOKEN})

    response = client.post(LOGOUT_URL, {"csrfmiddlewaretoken": CSRF_TOKEN})

    assert response.status_code == 302
    assert response["Location"] == LOGOUT_REDIRECT_URL


def test_logout_get_is_allowed_when_opted_in(settings):
    """ALLOW_LOGOUT_GET_METHOD=True restores GET logout for deployments that need it."""
    settings.ALLOW_LOGOUT_GET_METHOD = True
    settings.OIDC_OP_LOGOUT_ENDPOINT = IDP_LOGOUT_ENDPOINT
    user = UserFactory()
    client = _logged_in_client(user)

    response = client.get(LOGOUT_URL)

    assert response.status_code == 302
    assert response["Location"].startswith(f"{IDP_LOGOUT_ENDPOINT}?")
