"""Tests for the email layout shared by La Suite products."""

from django.utils.html import format_html

import pytest

from core.mail import get_branding_context, get_plain_text_context, send_templated_email

pytestmark = pytest.mark.django_db

CONTEXT = {
    "title": "My title",
    "message": "My message",
    "link": "https://example.com/some-link/",
    "button_label": "Confirm",
}


@pytest.fixture(name="government_branding")
def fixture_government_branding(settings):
    """Configure a government instance."""
    settings.EMAIL_URL_APP = "https://chat.example.com"
    settings.EMAIL_APP_NAME = "Chat"
    settings.EMAIL_BRAND_NAME = "My brand"
    settings.EMAIL_LOGO_IMG = "https://cdn.example.com/logo.png"
    settings.EMAIL_GOVERNMENT_BRANDING = True
    return settings


@pytest.fixture(name="no_branding")
def fixture_no_branding(settings):
    """Configure an instance with no logo and no government branding."""
    settings.EMAIL_BRAND_NAME = "My brand"
    settings.EMAIL_LOGO_IMG = None
    settings.EMAIL_GOVERNMENT_BRANDING = False
    return settings


@pytest.mark.usefixtures("government_branding")
def test_mail_branding_context_government():
    """A government instance gets the Marianne font and the government and suite logos."""
    assert get_branding_context() == {
        "app_name": "Chat",
        "brandname": "My brand",
        "domain": "https://chat.example.com",
        "logo_img": "https://cdn.example.com/logo.png",
        "font_family": "Marianne",
        "font_stack": "Marianne, Arial, Helvetica, sans-serif",
        "font_regular_url": "https://chat.example.com/assets/fonts/Marianne-Regular.woff2",
        "font_bold_url": "https://chat.example.com/assets/fonts/Marianne-Bold.woff2",
        "government_logo_img": "https://chat.example.com/assets/email/logo-gouvernement.png",
        "suite_logo_img": "https://chat.example.com/assets/email/logo-lasuite.png",
        "suite_url": "https://lasuite.numerique.gouv.fr",
    }


@pytest.mark.usefixtures("no_branding")
def test_mail_branding_context_not_government(settings):
    """Other instances get fonts every email client knows, and no government logo."""
    settings.EMAIL_URL_APP = "https://chat.example.com"
    settings.EMAIL_APP_NAME = "Chat"

    assert get_branding_context() == {
        "app_name": "Chat",
        "brandname": "My brand",
        "domain": "https://chat.example.com",
        "logo_img": None,
        "font_stack": "Arial, Helvetica, sans-serif",
    }


def test_mail_plain_text_context():
    """HTML marked safe becomes plain text; escaped user content is restored as typed."""
    context = {
        "message": format_html("<strong>{}</strong> shared {}", "Alice", "R&D <notes>"),
        "title": "R&D",
        "count": 3,
    }

    assert get_plain_text_context(context) == {
        "message": "Alice shared R&D <notes>",
        "title": "R&D",
        "count": 3,
    }


def test_mail_send_templated_email(mailoutbox):
    """The html and plain text versions of the template are sent to the recipients."""
    send_templated_email("my subject", ["a@example.com", "b@example.com"], "invitation", CONTEXT)

    [email] = mailoutbox
    assert email.subject == "My subject"
    assert email.to == ["a@example.com", "b@example.com"]
    assert "My message" in email.body
    html, mimetype = email.alternatives[0]
    assert mimetype == "text/html"
    assert 'href="https://example.com/some-link/"' in html


def test_mail_send_templated_email_subject_case(mailoutbox):
    """Only the first letter of the subject is uppercased, names keep their case."""
    send_templated_email("alice Martin shared Q3 Report", ["a@example.com"], "invitation", CONTEXT)

    assert mailoutbox[0].subject == "Alice Martin shared Q3 Report"


def test_mail_send_templated_email_plain_text_not_escaped(mailoutbox):
    """The plain text version shows quotes and ampersands as typed, not as entities."""
    send_templated_email(
        "my subject", ["a@example.com"], "invitation", {**CONTEXT, "title": 'R&D "notes"'}
    )

    body = mailoutbox[0].body
    assert 'R&D "notes"' in body
    assert "&amp;" not in body


@pytest.mark.usefixtures("government_branding")
def test_mail_send_templated_email_branding_wins(mailoutbox):
    """A caller cannot override the instance branding through its context."""
    send_templated_email(
        "my subject", ["a@example.com"], "invitation", {**CONTEXT, "brandname": "Fake"}
    )

    html = mailoutbox[0].alternatives[0][0]
    assert 'alt="My brand"' in html
    assert "Fake" not in html


@pytest.mark.usefixtures("government_branding")
def test_mail_send_templated_email_government_branding(mailoutbox):
    """A government instance shows its logos and loads the Marianne font."""
    send_templated_email("my subject", ["a@example.com"], "invitation", CONTEXT)

    email = mailoutbox[0]
    html = email.alternatives[0][0]
    assert 'src="https://cdn.example.com/logo.png"' in html
    assert 'src="https://chat.example.com/assets/email/logo-gouvernement.png"' in html
    assert 'src="https://chat.example.com/assets/email/logo-lasuite.png"' in html
    assert 'href="https://lasuite.numerique.gouv.fr"' in html
    assert 'url("https://chat.example.com/assets/fonts/Marianne-Regular.woff2")' in html
    assert 'url("https://chat.example.com/assets/fonts/Marianne-Bold.woff2")' in html
    assert "font-family:Marianne, Arial, Helvetica, sans-serif" in html
    # Not "The Chat team": the name may hold its own article, as "L'Assistant"
    assert "Chat team" in email.body
    assert "The Chat team" not in email.body


@pytest.mark.usefixtures("no_branding")
def test_mail_send_templated_email_no_branding(mailoutbox):
    """Without a logo nor government branding, only the banner icon is shown."""
    send_templated_email("my subject", ["a@example.com"], "invitation", CONTEXT)

    email = mailoutbox[0]
    html = email.alternatives[0][0]
    assert "@font-face" not in html
    assert "Marianne" not in html
    assert html.count("<img") == 1
    assert "/assets/email/icon-users.png" in html
    assert "My message" in email.body


@pytest.mark.usefixtures("government_branding")
def test_mail_send_templated_email_no_brand_name(settings, mailoutbox):
    """Without a brand name, the footer never shows "None" in place of it."""
    settings.EMAIL_BRAND_NAME = None

    send_templated_email("my subject", ["a@example.com"], "invitation", CONTEXT)

    email = mailoutbox[0]
    html = email.alternatives[0][0]
    assert "None" not in html
    assert "None" not in email.body
    assert 'alt=""' in html
