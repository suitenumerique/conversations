"""Tests for the OIDC_ALLOWED_EMAIL_DOMAINS validation in post_setup."""

import pytest

from conversations.settings import Base


@pytest.mark.parametrize(
    "domains",
    [
        ["gouv.fr"],
        ["*.gouv.fr"],
        ["anct.gouv.fr", "*.anct.gouv.fr"],
        [" *.gouv.fr "],
        ["gouv.fr", ""],
        [],
    ],
)
def test_valid_allowed_email_domains_pass(domains):
    """Domain names and subdomain wildcards are accepted."""

    class TestSettings(Base):
        """Fake test settings with valid allowed email domains."""

        OIDC_ALLOWED_EMAIL_DOMAINS = domains

    TestSettings().post_setup()


@pytest.mark.parametrize(
    "entry",
    ["*", "*gouv.fr", "@gouv.fr", ".gouv.fr", "gouv", "gouv.fr.", "gouv fr", "*.*.gouv.fr"],
)
def test_invalid_allowed_email_domain_raises(entry):
    """A badly written entry would deny everybody, so it must fail at boot."""

    class TestSettings(Base):
        """Fake test settings with an invalid allowed email domain."""

        OIDC_ALLOWED_EMAIL_DOMAINS = ["gouv.fr", entry]

    with pytest.raises(ValueError) as excinfo:
        TestSettings().post_setup()

    assert "OIDC_ALLOWED_EMAIL_DOMAINS" in str(excinfo.value)
