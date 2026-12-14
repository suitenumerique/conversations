"""Management command to delete the stored files of deleted conversations and projects."""

from itertools import batched
from uuid import UUID

from django.core.files.storage import default_storage
from django.core.management.base import BaseCommand

from chat.models import ChatConversation, ChatProject
from chat.storage_cleanup import StorageCleanupError, delete_holder_files

BATCH_SIZE = 1000


def _holder_ids(folders):
    """Keep the folders named after an id: the others are not a holder's."""
    for folder in folders:
        try:
            yield str(UUID(folder))
        except ValueError:
            continue


class Command(BaseCommand):
    """Delete the folders of conversations and projects that no longer exist.

    Deletes made before every path cleaned up storage (generated decks, admin
    deletes) left their files behind. Counts them only, unless --delete is given.
    """

    help = __doc__

    def add_arguments(self, parser):
        parser.add_argument(
            "--delete", action="store_true", help="Delete the files instead of counting folders."
        )

    def handle(self, *args, **options):
        try:
            folders, _names = default_storage.listdir("")
        except FileNotFoundError:
            folders = []  # A file system storage where nothing was ever stored.

        orphans = []
        for batch in batched(_holder_ids(folders), BATCH_SIZE, strict=False):
            live = {
                str(pk)
                for model in (ChatConversation, ChatProject)
                for pk in model.objects.filter(pk__in=batch).values_list("pk", flat=True)
            }
            orphans += [holder_id for holder_id in batch if holder_id not in live]

        if not options["delete"]:
            self.stdout.write(f"{len(orphans)} orphan folders; run with --delete to delete them.")
            return
        deleted = failed = 0
        for holder_id in orphans:
            try:
                deleted += delete_holder_files(holder_id)
            except StorageCleanupError as exc:
                deleted += exc.deleted
                failed += 1
        self.stdout.write(f"{deleted} files deleted from {len(orphans)} orphan folders.")
        if failed:
            self.stderr.write(f"{failed} folders not fully deleted (see logs); run it again.")
