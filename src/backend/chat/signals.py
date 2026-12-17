"""Signal receivers of the chat application."""

from django.db import transaction
from django.db.models.signals import post_delete
from django.dispatch import receiver

from chat.models import ChatConversation, ChatProject


@receiver(post_delete, sender=ChatConversation)
@receiver(post_delete, sender=ChatProject)
def delete_stored_files(sender, instance, using, **kwargs):  # pylint: disable=unused-argument
    """Delete a deleted conversation's or project's files once the delete is committed.

    A signal, not the API views, so that every delete path cleans storage up:
    the API, the admin, a project's bulk conversation delete and a user's
    cascade. Done in a task, after the commit: a rolled-back delete keeps its
    files, and a large project does not hold the request.
    """
    # Imported here: chat.tasks needs libmagic, absent when the image build runs
    # collectstatic, which loads this module through ChatDefaultConfig.ready().
    from chat.tasks import (  # noqa: PLC0415  # pylint: disable=import-outside-toplevel
        delete_holder_files_task,
    )

    holder_id = str(instance.pk)
    transaction.on_commit(
        lambda: delete_holder_files_task.delay(holder_id), using=using, robust=True
    )
