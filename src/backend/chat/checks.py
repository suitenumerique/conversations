"""System checks of the chat application."""

from urllib.parse import urlparse

from django.conf import settings
from django.core.checks import Error, register


@register()
def check_email_url_app(app_configs, **kwargs):  # pylint: disable=unused-argument
    """EMAIL_URL_APP must be a full URL: the links of sharing emails are built on it."""
    url = urlparse(settings.EMAIL_URL_APP or "")
    if url.scheme in ("http", "https") and url.netloc:
        return []
    return [
        Error(
            "EMAIL_URL_APP must be the public URL of the frontend, with its scheme.",
            hint="Set DJANGO_EMAIL_URL_APP, e.g. https://assistant.example.com",
            id="chat.E001",
        )
    ]
