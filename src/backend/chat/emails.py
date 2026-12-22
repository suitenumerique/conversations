"""Emails sent by the chat application."""

import smtplib

from django.conf import settings
from django.contrib.sites.models import Site
from django.core.mail import send_mail
from django.template.loader import render_to_string
from django.utils.formats import date_format
from django.utils.text import capfirst
from django.utils.translation import gettext as _
from django.utils.translation import override

import structlog

from core.log_fields import safe_error_fields

from chat.models import ProjectRoleChoices

logger = structlog.get_logger(__name__)


def send_project_access_email(access, issuer):
    """Tell `access.user` that `issuer` gave them a role on a project.

    Written in the recipient's language.
    """
    recipient = access.user
    if not recipient.email:
        return
    _send_project_shared_email(
        recipient.email,
        language=recipient.language,
        project=access.project,
        role=access.role,
        issuer=issuer,
        log_fields={"access_id": access.pk},
    )


def send_project_invitation_email(invitation, issuer):
    """Tell `invitation.email`, who has no account yet, that `issuer` invited them.

    The invitee has no language yet: the email is in the default one. Logging in
    with this email creates the account and accepts the invitation, so the email
    says which address to use, and until when.
    """
    _send_project_shared_email(
        invitation.email,
        language=None,
        project=invitation.project,
        role=invitation.role,
        issuer=issuer,
        log_fields={"invitation_id": invitation.pk},
        expires_at=invitation.expires_at,
    )


def _send_project_shared_email(  # pylint: disable=too-many-arguments  # noqa: PLR0913
    email, *, language, project, role, issuer, log_fields, expires_at=None
):
    """Email `email` that `issuer` gave them `role` on `project`.

    With `expires_at`, ask them to sign in with this address before that day.

    The project has no page yet, so the link opens the application.
    """
    # The Site domain has no scheme: links need one to work in mail clients
    domain = settings.EMAIL_URL_APP or f"https://{Site.objects.get_current().domain}"
    sender_name = issuer.full_name or issuer.email
    sender_name_email = f"{issuer.full_name} ({issuer.email})" if issuer.full_name else issuer.email

    with override(language or settings.LANGUAGE_CODE):
        role_label = str(ProjectRoleChoices(role).label).lower()
        context = {
            "brandname": settings.EMAIL_BRAND_NAME,
            "logo_img": settings.EMAIL_LOGO_IMG,
            "title": _("{name} shared a project with you").format(name=sender_name),
            "message": _('{name} gave you the role "{role}" on the following project:').format(
                name=sender_name_email, role=role_label
            ),
            "link": f"{domain}/",
            "link_label": project.title,
            "button_label": _("Open"),
        }
        if expires_at:
            context["note"] = _("Sign in with {email} before {date} to join the project.").format(
                email=email, date=date_format(expires_at, "DATE_FORMAT")
            )
        msg_html = render_to_string("mail/html/invitation.html", context)
        msg_plain = render_to_string("mail/text/invitation.txt", context)
        try:
            send_mail(
                capfirst(context["title"]),
                msg_plain,
                settings.EMAIL_FROM,
                [email],
                html_message=msg_html,
                fail_silently=False,
            )
        # The exception text can hold the recipient's address: log its type only
        except smtplib.SMTPException as exc:
            logger.error("project_share_email_failed", **log_fields, **safe_error_fields(exc))
