"""Signal handlers of the chat application."""

from django.contrib.auth import get_user_model
from django.db.models.signals import post_save, pre_delete
from django.dispatch import receiver

from chat.services.project_accesses import convert_invitations, delete_owned_projects_of


@receiver(pre_delete, sender=get_user_model())
def apply_access_loss_on_user_deletion(sender, instance, **kwargs):  # pylint: disable=unused-argument
    """Delete the projects a deleted user was the last owner of, once the deletion commits.

    Runs for single and bulk deletes (the admin's included). Other accesses and
    the user's own conversations go with the account through CASCADE.
    """
    delete_owned_projects_of(instance)


@receiver(post_save, sender=get_user_model())
def accept_project_invitations_on_user_creation(sender, instance, created, **kwargs):  # pylint: disable=unused-argument
    """Give a new account the roles its email was invited to."""
    if created:
        convert_invitations(instance)
