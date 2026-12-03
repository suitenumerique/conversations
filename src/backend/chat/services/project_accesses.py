"""Grant, change and revoke project accesses, and delete projects.

Access loss always follows the same rule: the user's conversations of the
project are detached (`project = NULL`), so they move to "Your chats" without
the project's instructions or files. Nobody's conversations are deleted.
"""

from django.conf import settings
from django.db import transaction
from django.utils.module_loading import import_string

import structlog

from chat.models import (
    ChatConversation,
    ChatConversationAttachment,
    ChatProject,
    ChatProjectAccess,
    ProjectRoleChoices,
)
from chat.services.storage import bulk_delete_s3_blobs
from chat.tasks import send_project_access_email_task

logger = structlog.get_logger(__name__)


class LastOwnerError(Exception):
    """The change would leave the project without an owner."""


class MemberCapError(Exception):
    """The project already has `PROJECT_MAX_MEMBERS` accesses."""


def _ensure_another_owner(access):
    """Raise LastOwnerError if `access` holds the project's only owner role.

    Locks the owner accesses, so two owners demoting or removing each other at
    the same time cannot both succeed. Call inside a transaction.
    """
    if access.role != ProjectRoleChoices.OWNER:
        return
    owners = ChatProjectAccess.objects.select_for_update().filter(
        project_id=access.project_id, role=ProjectRoleChoices.OWNER
    )
    if len(owners) <= 1:
        raise LastOwnerError


def add_access(project, user, role, issuer):
    """Give `user` a role on `project`, then email them.

    Raises MemberCapError when the project is full. The project row is locked
    so concurrent additions cannot go past the cap.
    """
    with transaction.atomic():
        ChatProject.objects.select_for_update().filter(pk=project.pk).first()
        if project.accesses.count() >= settings.PROJECT_MAX_MEMBERS:
            raise MemberCapError
        access = ChatProjectAccess.objects.create(project=project, user=user, role=role)
        transaction.on_commit(
            lambda: send_project_access_email_task.delay(str(access.pk), str(issuer.pk))
        )
    return access


def change_role(access, role):
    """Set the role of `access`, keeping at least one owner."""
    with transaction.atomic():
        if role != ProjectRoleChoices.OWNER:
            _ensure_another_owner(access)
        access.role = role
        access.save(update_fields=["role", "updated_at"])


def revoke_access(access):
    """Remove `access`, keeping at least one owner, and detach the user's conversations."""
    with transaction.atomic():
        _ensure_another_owner(access)
        ChatConversation.objects.filter(
            project_id=access.project_id, owner_id=access.user_id
        ).update(project=None)
        access.delete()


def delete_project(project):
    """Delete a project, its files and RAG collection; keep every conversation.

    Conversations of every member are detached. Their own attachments and
    collections are untouched. Backend and S3 failures are logged but never
    block the delete: a dangling collection or blob is preferable to a project
    nobody can remove. Markdown companions have their own `.md` key; keys are
    deduplicated for historical companions that still share their original's.
    """
    attachment_keys = set(
        ChatConversationAttachment.objects.filter(project=project).values_list("key", flat=True)
    )
    if project.collection_id:
        try:
            backend_class = import_string(settings.RAG_DOCUMENT_SEARCH_BACKEND)
            backend_class(collection_id=project.collection_id).delete_collection()
        except Exception:  # pylint: disable=broad-except
            logger.exception(
                "rag_collection_delete_failed",
                collection_id=project.collection_id,
                project_id=project.pk,
            )
    with transaction.atomic():
        ChatConversation.objects.filter(project=project).update(project=None)
        project.delete()
    bulk_delete_s3_blobs(attachment_keys)


def delete_owned_projects_of(user):
    """Apply the account-deletion rule to the projects `user` owns.

    A project with another owner keeps living: the user's access goes away with
    the account. A project `user` is the last owner of is deleted, which
    detaches every member's conversations.
    """
    for access in ChatProjectAccess.objects.filter(user=user, role=ProjectRoleChoices.OWNER):
        if (
            not access.project.accesses.filter(role=ProjectRoleChoices.OWNER)
            .exclude(user=user)
            .exists()
        ):
            delete_project(access.project)
