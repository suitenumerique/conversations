"""System checks for the chat application, run by `manage.py check` and `migrate`.

E001: the links of sharing emails are built on EMAIL_URL_APP, required unless
project sharing is disabled.

E101: a deployment that declares a connector the registry would refuse must not
ship: at runtime the declaration is only logged and left out, so nobody would
notice the connector is missing. The migrate job runs these checks and fails
on an error.
"""

from urllib.parse import urlparse

from django.conf import settings
from django.core import checks

from chat.connectors.registry import read_declarations


@checks.register()
def check_email_url_app(app_configs=None, **kwargs):  # pylint: disable=unused-argument
    """EMAIL_URL_APP must be a full URL: the links of sharing emails are built on it.

    Only the sharing endpoints send emails: nothing is required when they are disabled.
    """
    if settings.FEATURE_FLAGS.project_sharing.is_always_disabled:
        return []
    url = urlparse(settings.EMAIL_URL_APP or "")
    if url.scheme in ("http", "https") and url.netloc:
        return []
    return [
        checks.Error(
            "EMAIL_URL_APP must be the public URL of the frontend, with its scheme.",
            hint="Set DJANGO_EMAIL_URL_APP, e.g. https://assistant.example.com",
            id="chat.E001",
        )
    ]


@checks.register()
def check_connector_declarations(app_configs=None, **kwargs):  # pylint: disable=unused-argument
    """chat.E101: one error per declaration the registry refuses, or for the whole file."""
    return [
        checks.Error(
            error,
            hint=(
                "Fix or remove this declaration: until then it is left out and "
                "the connector is not offered. See docs/tools.md#declaring-a-connector."
            ),
            id="chat.E101",
        )
        for error in read_declarations().errors
    ]
