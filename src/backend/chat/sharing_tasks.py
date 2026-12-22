"""Celery tasks of project sharing: emails to people added or invited, invitation purge.

Kept apart from `chat.tasks`, which pulls in the LLM, RAG and file-generation
stacks: the signal handlers import these tasks while the apps load, in every
process, `collectstatic` of the image build included. Celery's autodiscovery
only looks for `tasks` modules; workers register these ones through that same
import (`chat.apps` -> `chat.signals` -> `chat.services.project_accesses`).
"""

from datetime import timedelta

from django.contrib.auth import get_user_model

import structlog

from chat.emails import send_project_access_email, send_project_invitation_email
from chat.models import ChatProjectAccess, ChatProjectInvitation
from conversations.celery_app import app

logger = structlog.get_logger(__name__)

User = get_user_model()

# How long an expired invitation stays listed for the project's admins
EXPIRED_INVITATION_RETENTION = timedelta(days=30)


@app.task(ignore_result=True)
def send_project_access_email_task(access_id, issuer_id):
    """Email a user who was just given access to a project.

    Takes ids, not objects, so the broker only carries small payloads. Does
    nothing when the access or the issuer is gone by the time it runs.
    """
    access = (
        ChatProjectAccess.objects.select_related("project", "user").filter(pk=access_id).first()
    )
    issuer = User.objects.filter(pk=issuer_id).first()
    if access is None or issuer is None:
        return
    send_project_access_email(access, issuer)


@app.task(ignore_result=True)
def send_project_invitation_email_task(invitation_id, issuer_id):
    """Email someone without an account who was just invited to a project.

    Takes ids, not objects, so the broker only carries small payloads. Does
    nothing when the invitation is gone or expired, or the issuer gone, by the
    time it runs.
    """
    invitation = (
        ChatProjectInvitation.objects.valid()
        .select_related("project")
        .filter(pk=invitation_id)
        .first()
    )
    issuer = User.objects.filter(pk=issuer_id).first()
    if invitation is None or issuer is None:
        return
    send_project_invitation_email(invitation, issuer)


@app.task(ignore_result=True)
def purge_expired_invitations_task():
    """Delete the invitations expired for EXPIRED_INVITATION_RETENTION. Run by Celery beat.

    They hold the email of people who never created an account: it must not be
    kept indefinitely.
    """
    count, _ = ChatProjectInvitation.objects.expired(
        for_at_least=EXPIRED_INVITATION_RETENTION
    ).delete()
    logger.info("expired_project_invitations_purged", count=count)
