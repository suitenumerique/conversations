"""Emails sent by the chat application."""

import smtplib

from django.conf import settings
from django.contrib.sites.models import Site
from django.core.mail import send_mail
from django.template.loader import render_to_string
from django.utils.text import capfirst
from django.utils.translation import gettext as _
from django.utils.translation import override

import structlog

from core.log_fields import safe_error_fields

from chat.models import ProjectRoleChoices

logger = structlog.get_logger(__name__)


def send_project_access_email(access, issuer):
    """Tell `access.user` that `issuer` gave them a role on a project.

    Written in the recipient's language. The project has no page yet, so the
    link opens the application.
    """
    recipient = access.user
    if not recipient.email:
        return
    # The Site domain has no scheme: links need one to work in mail clients
    domain = settings.EMAIL_URL_APP or f"https://{Site.objects.get_current().domain}"
    sender_name = issuer.full_name or issuer.email
    sender_name_email = f"{issuer.full_name} ({issuer.email})" if issuer.full_name else issuer.email

    with override(recipient.language or settings.LANGUAGE_CODE):
        role = str(ProjectRoleChoices(access.role).label).lower()
        context = {
            "brandname": settings.EMAIL_BRAND_NAME,
            "logo_img": settings.EMAIL_LOGO_IMG,
            "title": _("{name} shared a project with you").format(name=sender_name),
            "message": _('{name} gave you the role "{role}" on the following project:').format(
                name=sender_name_email, role=role
            ),
            "link": f"{domain}/",
            "link_label": access.project.title,
            "button_label": _("Open"),
        }
        msg_html = render_to_string("mail/html/invitation.html", context)
        msg_plain = render_to_string("mail/text/invitation.txt", context)
        try:
            send_mail(
                capfirst(context["title"]),
                msg_plain,
                settings.EMAIL_FROM,
                [recipient.email],
                html_message=msg_html,
                fail_silently=False,
            )
        # The exception text can hold the recipient's address: log its type only
        except smtplib.SMTPException as exc:
            logger.error(
                "project_access_email_failed", access_id=access.pk, **safe_error_fields(exc)
            )
