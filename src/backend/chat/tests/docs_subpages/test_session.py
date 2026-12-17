"""Tests for the session access of the sub-pages import worker."""

from importlib import import_module

from django.conf import settings

import pytest

from chat.docs_subpages.session import LiveSession, load_user_session

pytestmark = pytest.mark.django_db


def _store(**data):
    store = import_module(settings.SESSION_ENGINE).SessionStore()
    store.update(data)
    store.save()
    return store


def test_load_user_session_reads_the_store():
    """The worker reads the user's session from the session key alone."""
    store = _store(oidc_access_token="tok")

    session = load_user_session(store.session_key)

    assert session.get("oidc_access_token") == "tok"


@pytest.mark.parametrize("session_key", ["", "missing-session-key"])
def test_load_user_session_missing(session_key):
    """An unknown, expired or empty key gives no session."""
    assert load_user_session(session_key) is None


def test_live_session_reads_the_current_token():
    """Each read sees the token the user's session holds right now."""
    store = _store(oidc_access_token="first")
    live = LiveSession(store.session_key)
    assert live.get("oidc_access_token") == "first"

    store["oidc_access_token"] = "refreshed"
    store.save()
    assert live.get("oidc_access_token") == "refreshed"

    store.delete()
    assert live.get("oidc_access_token") is None
