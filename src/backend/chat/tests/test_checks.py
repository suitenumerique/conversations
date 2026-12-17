"""System checks of the chat application."""

import pytest

from chat.checks import check_email_url_app


@pytest.mark.parametrize("url", [None, "", "example.com", "ftp://example.com", "https://"])
def test_check_email_url_app_refuses_what_is_not_a_full_url(settings, url):
    """Without a scheme and a host, the links of sharing emails go nowhere."""
    settings.EMAIL_URL_APP = url

    assert [error.id for error in check_email_url_app(None)] == ["chat.E001"]


@pytest.mark.parametrize("url", ["https://assistant.example.com", "http://localhost:3000/"])
def test_check_email_url_app_accepts_a_full_url(settings, url):
    """A URL with its scheme and host passes."""
    settings.EMAIL_URL_APP = url

    assert not check_email_url_app(None)
