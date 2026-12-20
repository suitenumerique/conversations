"""Remove the slugs of retired connectors from every user's opt-ins."""

from django.core.management.base import BaseCommand

from chat.connectors.lifecycle import retire_connectors


class Command(BaseCommand):
    """Run after declaring a connector `retired`. Safe to rerun."""

    help = "Remove the slugs of connectors declared retired from every user's opt-ins."

    def handle(self, *args, **options):
        removed = retire_connectors()
        if not removed:
            self.stdout.write("No connector is declared retired.")
        for slug, users in removed.items():
            self.stdout.write(f"{slug}: removed from {users} user(s).")
