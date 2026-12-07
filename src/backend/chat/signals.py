"""Signal handlers of the chat application."""

from django.contrib.auth import get_user_model
from django.db import transaction
from django.db.models.signals import post_delete, post_save, pre_delete
from django.dispatch import receiver

from chat.models import ChatConversation, ChatProject
from chat.services.project_accesses import convert_invitations, delete_owned_projects_of
from chat.storage_cleanup import delete_holder_files_task


@receiver(pre_delete, sender=get_user_model())
def apply_access_loss_on_user_deletion(sender, instance, **kwargs):  # pylint: disable=unused-argument
    """Delete the projects a deleted user was the last owner of, once the deletion commits.

    Runs for single and bulk deletes (the admin's included). Other accesses and
    the user's own conversations go with the account through CASCADE.
    """
    delete_owned_projects_of(instance)


@receiver(post_delete, sender=ChatConversation)
@receiver(post_delete, sender=ChatProject)
def delete_stored_files(sender, instance, using, **kwargs):  # pylint: disable=unused-argument
    """Delete a deleted conversation's or project's files once the delete is committed.

    A signal, not the API views, so that every delete path cleans storage up:
    the API, the admin, `delete_project` and a user's cascade. Done in a
    task, after the commit: a rolled-back delete keeps its files, and a large
    project does not hold the request.
    """
    holder_id = str(instance.pk)
    transaction.on_commit(
        lambda: delete_holder_files_task.delay(holder_id), using=using, robust=True
    )


@receiver(post_save, sender=get_user_model())
def accept_project_invitations_on_user_creation(sender, instance, created, **kwargs):  # pylint: disable=unused-argument
    """Give a new account the roles its email was invited to."""
    if created:
        convert_invitations(instance)
