"""Grant, change and revoke project accesses, and delete projects.

Access loss always follows the same rule: the user's conversations of the
project are detached (`project = NULL`), so they move to "Your chats" without
the project's instructions or files. Nobody's conversations are deleted.
"""

from django.conf import settings
from django.db import transaction
from django.http import Http404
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
from chat.sharing_tasks import send_project_access_email_task

logger = structlog.get_logger(__name__)


class LastOwnerError(Exception):
    """The change would leave the project without an owner."""


class MemberCapError(Exception):
    """The project already has `PROJECT_MAX_MEMBERS` accesses."""


class NotAllowedError(Exception):
    """Under the project lock, the caller turns out not to be allowed the change."""


def _lock_project_of(access):
    """Lock the project of `access`, then re-read its role. Call inside a transaction.

    Every role change, removal and conversation creation on the project waits
    on this lock, so the role read here cannot change before the transaction
    ends: two owners demoting or removing each other, or a promotion racing a
    removal, cannot leave the project without an owner. Raises Http404 if the
    access was removed meanwhile.

    The project is read again too, without the caller's role annotated by the
    view: abilities computed after this call see the roles as they are now.
    """
    project = ChatProject.objects.select_for_update().filter(pk=access.project_id).first()
    try:
        access.refresh_from_db(fields=["role"])
    except ChatProjectAccess.DoesNotExist as error:
        raise Http404 from error
    access.project = project


def _ensure_another_owner(access):
    """Raise LastOwnerError if `access` holds the project's only owner role.

    Call after `_lock_project_of(access)`.
    """
    if access.role != ProjectRoleChoices.OWNER:
        return
    if access.project.accesses.filter(role=ProjectRoleChoices.OWNER).count() <= 1:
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
        # Robust: a broker failure must not turn the committed access into an error.
        transaction.on_commit(
            lambda: send_project_access_email_task.delay(str(access.pk), str(issuer.pk)),
            robust=True,
        )
    return access


def change_role(access, role, caller=None):
    """Set the role of `access`, keeping at least one owner.

    With `caller`, their right to give `role` is checked again under the lock:
    their role or the target's may have changed since the view checked them.
    Raises NotAllowedError then.
    """
    with transaction.atomic():
        _lock_project_of(access)
        if caller is not None and role not in access.get_abilities(caller)["set_role_to"]:
            raise NotAllowedError
        if role != ProjectRoleChoices.OWNER:
            _ensure_another_owner(access)
        access.role = role
        access.save(update_fields=["role", "updated_at"])


def revoke_access(access, caller=None):
    """Remove `access`, keeping at least one owner, and detach the user's conversations.

    With `caller`, their right to remove it is checked again under the lock, as
    in `change_role`. Raises NotAllowedError then.
    """
    with transaction.atomic():
        _lock_project_of(access)
        if caller is not None and not access.get_abilities(caller)["destroy"]:
            raise NotAllowedError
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

    The rows go first: if deleting them fails, the project keeps its files and
    collection. Callers must not hold a transaction open around this call.
    """
    project_id, collection_id = project.pk, project.collection_id
    attachment_keys = set(
        ChatConversationAttachment.objects.filter(project=project).values_list("key", flat=True)
    )
    with transaction.atomic():
        ChatConversation.objects.filter(project=project).update(project=None)
        project.delete()
    if collection_id:
        try:
            backend_class = import_string(settings.RAG_DOCUMENT_SEARCH_BACKEND)
            backend_class(collection_id=collection_id).delete_collection()
        except Exception:  # pylint: disable=broad-except
            logger.exception(
                "rag_collection_delete_failed",
                collection_id=collection_id,
                project_id=project_id,
            )
    bulk_delete_s3_blobs(attachment_keys)


def delete_owned_projects_of(user):
    """Apply the account-deletion rule to the projects `user` owns, once the deletion commits.

    A project with another owner keeps living: the user's access goes away with
    the account. A project left without any owner is deleted, which detaches
    every member's conversations.

    Call before `user` is deleted. The projects are only looked at once the
    deletion is committed: a bulk delete removes co-owners together, and a
    rolled-back deletion must leave the project's files and collection alone.

    The projects are locked until the deletion commits (Django sends `pre_delete`
    inside the deletion's transaction): a co-owner stepping down meanwhile waits,
    then finds they are the last owner, instead of leaving the project without
    one. Locked in id order, so two bulk deletions cannot deadlock.
    """
    project_ids = list(
        ChatProjectAccess.objects.filter(user=user, role=ProjectRoleChoices.OWNER).values_list(
            "project_id", flat=True
        )
    )
    if project_ids:
        list(ChatProject.objects.select_for_update().filter(pk__in=project_ids).order_by("pk"))
        transaction.on_commit(lambda: _delete_ownerless_projects(project_ids))


def _delete_ownerless_projects(project_ids):
    """Delete the projects among `project_ids` that no longer have an owner.

    A failure on one project does not stop the others. A project left behind
    keeps no owner access, so it can still be found and deleted later.
    """
    for project in ChatProject.objects.filter(pk__in=project_ids).exclude(
        accesses__role=ProjectRoleChoices.OWNER
    ):
        try:
            delete_project(project)
        except Exception:  # pylint: disable=broad-except
            logger.exception("ownerless_project_delete_failed", project_id=project.pk)
