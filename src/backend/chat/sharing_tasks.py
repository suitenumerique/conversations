"""Celery tasks of project sharing: the emails sent to people added or invited.

Kept apart from `chat.tasks`, which pulls in the LLM, RAG and file-generation
stacks: the signal handlers import these tasks while the apps load, in every
process, `collectstatic` of the image build included. Celery's autodiscovery
only looks for `tasks` modules; workers register these ones through that same
import (`chat.apps` -> `chat.signals` -> `chat.services.project_accesses`).
"""

from django.contrib.auth import get_user_model

from chat.emails import send_project_access_email, send_project_invitation_email
from chat.models import ChatProjectAccess, ChatProjectInvitation
from conversations.celery_app import app

User = get_user_model()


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
