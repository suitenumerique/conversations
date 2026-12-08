"""Render and send emails with the layout shared by La Suite products."""

import html

from django.conf import settings
from django.contrib.sites.models import Site
from django.core.mail import send_mail
from django.template.loader import render_to_string
from django.utils.html import strip_tags
from django.utils.safestring import SafeString
from django.utils.text import capfirst
from django.utils.translation import get_language, override

# Outlook on Windows needs a font it knows, or it falls back to Times New Roman
FALLBACK_FONTS = ["Arial", "Helvetica", "sans-serif"]
GOVERNMENT_FONT = "Marianne"
LA_SUITE_URL = "https://lasuite.numerique.gouv.fr"


def get_email_base_url():
    """Return the base url of the links put in emails."""
    return settings.EMAIL_URL_APP or Site.objects.get_current().domain


def get_branding_context():
    """Return the instance branding shared by all the email templates.

    The images and fonts are served by the frontend, at the base url of the
    links. The government font and logos are only shown on government instances.
    """
    domain = get_email_base_url()
    context = {
        "app_name": settings.EMAIL_APP_NAME,
        "brandname": settings.EMAIL_BRAND_NAME,
        "domain": domain,
        "logo_img": settings.EMAIL_LOGO_IMG,
        "font_stack": ", ".join(FALLBACK_FONTS),
    }
    if settings.EMAIL_GOVERNMENT_BRANDING:
        context |= {
            "font_family": GOVERNMENT_FONT,
            "font_stack": ", ".join([GOVERNMENT_FONT, *FALLBACK_FONTS]),
            "font_regular_url": f"{domain}/assets/fonts/Marianne-Regular.woff2",
            "font_bold_url": f"{domain}/assets/fonts/Marianne-Bold.woff2",
            "government_logo_img": f"{domain}/assets/email/logo-gouvernement.png",
            "suite_logo_img": f"{domain}/assets/email/logo-lasuite.png",
            "suite_url": LA_SUITE_URL,
        }
    return context


def get_plain_text_context(context):
    """Return the context used to render the plain text version of an email.

    Values marked safe hold HTML meant for the html version: their tags and entities
    are removed so that they read well as plain text.
    """
    return {
        key: html.unescape(strip_tags(value)) if isinstance(value, SafeString) else value
        for key, value in context.items()
    }


def send_templated_email(subject, recipients, template_name, context, language=None):
    """Render the html and plain text versions of a mail template and send them.

    `template_name` is the name of a template built from src/mail/mjml, without
    extension. The instance branding wins over the caller's context. Sending
    errors are raised: the caller logs them with its own identifiers.
    """
    context = {**context, **get_branding_context()}

    with override(language or get_language()):
        msg_html = render_to_string(f"mail/html/{template_name}.html", context)
        msg_plain = render_to_string(
            f"mail/text/{template_name}.txt", get_plain_text_context(context)
        )
        # Only the first letter is uppercased: str.capitalize would lowercase the
        # rest, names and project titles included.
        send_mail(
            capfirst(str(subject)),
            msg_plain,
            settings.EMAIL_FROM,
            recipients,
            html_message=msg_html,
            fail_silently=False,
        )
