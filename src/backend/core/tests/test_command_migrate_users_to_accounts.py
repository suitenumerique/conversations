"""Tests for the setup of the `migrate_users_to_accounts` command of django-lasuite."""

import json

from django.core.management import call_command

import pytest
import responses

from core import models
from core.authentication.backends import OIDCAuthenticationBackend
from core.factories import UserFactory

pytestmark = pytest.mark.django_db

ISSUER = "http://accounts:8000/api/v1.0/o"
IMPORT_ENDPOINT = f"{ISSUER}/users-import/"


@pytest.fixture(autouse=True)
def reset_user_model():
    """Remove the users left by other tests: the command sends every user."""
    models.User.objects.all().delete()


@responses.activate
def test_migrate_users_to_accounts_skips_users_logged_in_through_accounts(monkeypatch, settings):
    """
    A login stores the issuer of the sub, so the command only sends the other users,
    and stores their accounts sub and issuer.
    """
    settings.OIDC_OP_URL = ISSUER
    settings.OIDC_OP_USERS_IMPORT_ENDPOINT = IMPORT_ENDPOINT

    logged_in_user = UserFactory(sub="former-sub-1")
    waiting_user = UserFactory(sub="former-sub-2")

    monkeypatch.setattr(
        OIDCAuthenticationBackend,
        "get_userinfo",
        lambda *args: {"sub": "accounts-sub-1", "email": logged_in_user.email},
    )
    OIDCAuthenticationBackend().get_or_create_user(
        access_token="test-token", id_token=None, payload={"iss": ISSUER}
    )
    logged_in_user.refresh_from_db()
    assert (logged_in_user.sub, logged_in_user.issuer) == ("accounts-sub-1", ISSUER)

    import_request = responses.post(
        IMPORT_ENDPOINT,
        json={
            "results": [
                {
                    "pk": str(waiting_user.pk),
                    "sub": "former-sub-2",
                    "status": "identity_provider",
                    "accounts_sub": "accounts-sub-2",
                }
            ]
        },
    )
    call_command("migrate_users_to_accounts")

    assert import_request.call_count == 1
    assert json.loads(import_request.calls[0].request.body)["users"] == [
        {"pk": str(waiting_user.pk), "sub": "former-sub-2", "email": waiting_user.email}
    ]
    waiting_user.refresh_from_db()
    assert (waiting_user.sub, waiting_user.issuer) == ("accounts-sub-2", ISSUER)
