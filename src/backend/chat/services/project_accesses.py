"""Grant, change and revoke project accesses, and delete projects.

Access loss always follows the same rule: the user's conversations of the
project are detached (`project = NULL`), so they move to "Your chats" without
the project's instructions or files. Nobody's conversations are deleted.
"""

from django.conf import settings
from django.contrib.auth import get_user_model
from django.core.exceptions import ObjectDoesNotExist
from django.db import connection, transaction
from django.http import Http404
from django.utils.module_loading import import_string

import structlog

from chat.models import (
    MANAGEABLE_PROJECT_ROLES,
    ChatConversation,
    ChatProject,
    ChatProjectAccess,
    ChatProjectInvitation,
    ProjectRoleChoices,
)
from chat.sharing_tasks import send_project_access_email_task, send_project_invitation_email_task

logger = structlog.get_logger(__name__)

User = get_user_model()

# First key of the advisory locks taken on an email, see `_lock_email`
EMAIL_LOCK_CLASS = 1


class LastOwnerError(Exception):
    """The change would leave the project without an owner."""


class MemberCapError(Exception):
    """The project already has `PROJECT_MAX_MEMBERS` accesses and pending invitations."""


class NotAllowedError(Exception):
    """Under the project lock, the caller turns out not to be allowed the change."""


class AccountExistsError(Exception):
    """The email to invite belongs to an account, created since it was checked."""


def _lock_email(email):
    """Serialize inviting `email` with the creation of its account. Call inside a transaction.

    `invite` and `convert_invitations` both take this lock first: an invitation
    is either seen by the account creation that converts it, or refused because
    the account exists.
    """
    with connection.cursor() as cursor:
        cursor.execute("SELECT pg_advisory_xact_lock(%s, hashtext(%s))", [EMAIL_LOCK_CLASS, email])


def _lock_project_of(access):
    """Lock the project of `access`, then re-read its role. Call inside a transaction.

    `access` may also be an invitation, read again the same way.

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
    except ObjectDoesNotExist as error:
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


def _ensure_room_for_one_more(project):
    """Raise MemberCapError if `project` holds `PROJECT_MAX_MEMBERS` people already.

    Accesses and pending invitations both count; expired invitations do not.
    Locks the project row, so concurrent additions cannot go past the cap. Call
    inside a transaction.
    """
    ChatProject.objects.select_for_update().filter(pk=project.pk).first()
    people = project.accesses.count() + project.invitations.valid().count()
    if people >= settings.PROJECT_MAX_MEMBERS:
        raise MemberCapError


def _ensure_may_grant(project, issuer, role):
    """Raise NotAllowedError if `issuer` may not grant `role` on `project` now.

    Reads the issuer's role from the database: it may have changed since the
    view checked it. Call after `_ensure_room_for_one_more`, which locks the project.
    """
    issuer_role = project.accesses.filter(user=issuer).values_list("role", flat=True).first()
    if role not in MANAGEABLE_PROJECT_ROLES.get(issuer_role, []):
        raise NotAllowedError


def cancel_invitations_beyond_role(access, role):
    """Cancel the project's invitations sent by the user of `access` that `role` cannot grant.

    `role` is the one they are left with, None when removed. Otherwise they
    could come back through an invitation sent to another of their addresses.
    Call with the project locked: conversions wait on the same lock.
    """
    access.project.invitations.filter(issuer_id=access.user_id).exclude(
        role__in=MANAGEABLE_PROJECT_ROLES.get(role, [])
    ).delete()


def add_access(project, user, role, issuer):
    """Give `user` a role on `project`, then email them.

    Raises MemberCapError when the project is full, and NotAllowedError when
    `issuer` may no longer grant `role`.
    """
    with transaction.atomic():
        _ensure_room_for_one_more(project)
        _ensure_may_grant(project, issuer, role)
        access = ChatProjectAccess.objects.create(project=project, user=user, role=role)
        # Robust: a broker failure must not turn the committed access into an error.
        transaction.on_commit(
            lambda: send_project_access_email_task.delay(str(access.pk), str(issuer.pk)),
            robust=True,
        )
    return access


def invite(project, email, role, issuer):
    """Invite `email`, who has no account yet, to `project` as `role`, then email them.

    An expired invitation to `email` is replaced. Raises MemberCapError when the
    project is full, NotAllowedError when `issuer` may no longer grant `role`,
    and AccountExistsError when the account was created since the email was
    checked: it would never convert the invitation.
    """
    with transaction.atomic():
        _lock_email(email)
        if User.objects.filter(email=email).exists():
            raise AccountExistsError
        _ensure_room_for_one_more(project)
        _ensure_may_grant(project, issuer, role)
        project.invitations.expired().filter(email=email).delete()
        invitation = ChatProjectInvitation.objects.create(
            project=project, email=email, role=role, issuer=issuer
        )
        # Robust: a broker failure must not turn the committed invitation into an error.
        transaction.on_commit(
            lambda: send_project_invitation_email_task.delay(str(invitation.pk), str(issuer.pk)),
            robust=True,
        )
    return invitation


def convert_invitations(user):
    """Turn the valid invitations to `user`'s email into accesses, then delete them.

    Called when the account is created. The invitations were already counted
    in the member cap, so it is not checked again. Expired invitations stay,
    for the admins to see and cancel.

    Their projects are locked first, as `add_access` and `invite` do, then the
    invitations are read again: one cancelled, changed or expired meanwhile is
    taken as it is now. An expired one frees its seat, which may be taken.
    """
    if not user.email:
        return
    with transaction.atomic():
        _lock_email(user.email)
        project_ids = list(
            ChatProjectInvitation.objects.filter(email=user.email).values_list(
                "project_id", flat=True
            )
        )
        if not project_ids:
            return
        list(
            ChatProject.objects.select_for_update()
            .filter(pk__in=project_ids)
            .order_by("pk")
            .values_list("pk", flat=True)
        )
        invitations = list(
            ChatProjectInvitation.objects.valid().select_for_update().filter(email=user.email)
        )
        if not invitations:
            return
        ChatProjectAccess.objects.bulk_create(
            [
                ChatProjectAccess(project_id=invitation.project_id, user=user, role=invitation.role)
                for invitation in invitations
            ],
            ignore_conflicts=True,
        )
        ChatProjectInvitation.objects.filter(
            pk__in=[invitation.pk for invitation in invitations]
        ).delete()
    logger.info("project_invitations_converted", user_id=user.pk, count=len(invitations))


def change_role(access, role, caller=None):
    """Set the role of `access`, keeping at least one owner.

    The invitations they sent for roles they can no longer give are cancelled.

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
        cancel_invitations_beyond_role(access, role)


def revoke_access(access, caller=None):
    """Remove `access`, keeping at least one owner, and detach the user's conversations.

    The invitations they sent are cancelled.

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
        cancel_invitations_beyond_role(access, None)
        access.delete()


def change_invitation_role(invitation, role, caller):
    """Set the role of `invitation`, if `caller` may still give it under the project lock.

    `caller` becomes its issuer: it is cancelled if they lose the right to give this role.

    Raises NotAllowedError otherwise, and Http404 when it was cancelled meanwhile.
    """
    with transaction.atomic():
        _lock_project_of(invitation)
        if role not in invitation.get_abilities(caller)["set_role_to"]:
            raise NotAllowedError
        invitation.role = role
        invitation.issuer = caller
        invitation.save(update_fields=["role", "issuer", "updated_at"])


def cancel_invitation(invitation, caller):
    """Delete `invitation`, if `caller` may still do it under the project lock.

    Raises NotAllowedError otherwise, and Http404 when it was cancelled meanwhile.
    """
    with transaction.atomic():
        _lock_project_of(invitation)
        if not invitation.get_abilities(caller)["destroy"]:
            raise NotAllowedError
        invitation.delete()


def delete_project(project, caller):
    """Delete a project, its files and RAG collection, if `caller` still owns it.

    Ownership is checked again under the project lock: a co-owner may have
    demoted or removed `caller` since the view checked it. Raises
    NotAllowedError then. See `_delete_project` for what is deleted.
    """
    if not _delete_project(
        project,
        lambda: project.accesses.filter(user=caller, role=ProjectRoleChoices.OWNER).exists(),
    ):
        raise NotAllowedError


def _delete_project(project, may_delete):
    """Delete a project, its files and RAG collection; keep every conversation.

    `may_delete()` is checked under the project lock; return whether the
    project was deleted. Every role change, access creation and invitation
    conversion waits on that lock, so the check holds until the rows are gone.

    Conversations of every member are detached. Their own attachments and
    collections are untouched. A backend failure is logged but never blocks
    the delete: a dangling collection is preferable to a project nobody can
    remove. The project's files are deleted after the commit by `chat.signals`.

    The rows go first: if deleting them fails, the project keeps its files and
    collection. Callers must not hold a transaction open around this call.
    """
    project_id = project.pk
    with transaction.atomic():
        locked = ChatProject.objects.select_for_update().filter(pk=project_id).first()
        if locked is None:  # deleted meanwhile, with its files
            return True
        if not may_delete():
            return False
        collection_id = locked.collection_id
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
    return True


def delete_owned_projects_of(user):
    """Apply the account-deletion rule to the projects `user` owns, once the deletion commits.

    A project with another owner keeps living: the user's access goes away with
    the account. A project left without any owner is deleted, which detaches
    every member's conversations.

    Call before `user` is deleted. The projects are only looked at once the
    deletion is committed: a bulk delete removes co-owners together, and a
    rolled-back deletion must leave the project's files and collection alone.
    Robust: a bulk delete registers one callback per user, and a failing one must
    not skip the cleanup of the others.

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
        transaction.on_commit(lambda: _delete_ownerless_projects(project_ids), robust=True)


def _delete_ownerless_projects(project_ids):
    """Delete the projects among `project_ids` that no longer have an owner.

    A failure on one project does not stop the others. A project left behind
    keeps no owner access, so it can still be found and deleted later. The
    owners are counted again under the project lock: a project that gained one
    meanwhile (an owner invitation converted) is kept.
    """
    for project in ChatProject.objects.filter(pk__in=project_ids).exclude(
        accesses__role=ProjectRoleChoices.OWNER
    ):
        try:
            _delete_project(
                project,
                lambda project=project: (
                    not project.accesses.filter(role=ProjectRoleChoices.OWNER).exists()
                ),
            )
        except Exception:  # pylint: disable=broad-except
            logger.exception("ownerless_project_delete_failed", project_id=project.pk)
