"""Emails sent by the chat application."""

from django.conf import settings
from django.utils.formats import date_format
from django.utils.html import format_html
from django.utils.translation import gettext as _
from django.utils.translation import override

import structlog

from core.log_fields import safe_error_fields
from core.mail import get_email_base_url, send_templated_email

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

    The link opens the project's page, which starts a new conversation in it.
    """
    sender_name = issuer.full_name or issuer.email
    sender_html = (
        format_html("<strong>{}</strong> ({})", issuer.full_name, issuer.email)
        if issuer.full_name
        else format_html("<strong>{}</strong>", issuer.email)
    )

    with override(language or settings.LANGUAGE_CODE):
        title = _("{name} shared a project with you").format(name=sender_name)
        context = {
            "title": title,
            "message": format_html(
                _('{sender} gave you the role "{role}" on the project <strong>{title}</strong>.'),
                sender=sender_html,
                role=str(ProjectRoleChoices(role).label).lower(),
                title=project.title,
            ),
            "link": f"{get_email_base_url()}/projects/{project.pk}",
            "button_label": _("Open the project"),
        }
        if expires_at:
            context["note"] = _("Sign in with {email} before {date} to join the project.").format(
                email=email, date=date_format(expires_at, "DATE_FORMAT")
            )
        try:
            send_templated_email(title, [email], "invitation", context)
        # SMTPException is an OSError, like the errors of an unreachable server. The
        # exception text can hold the recipient's address: log its type only
        except OSError as exc:
            logger.error("project_share_email_failed", **log_fields, **safe_error_fields(exc))
