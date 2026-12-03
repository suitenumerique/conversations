"""Promote a saved RAG eval run to a baseline."""

from django.core.management.base import BaseCommand, CommandError

from chat.rag_evals.datasets import DATASETS
from chat.rag_evals.storage import promote_baseline


class Command(BaseCommand):
    """Copy a saved run to `baselines/<name>.json`."""

    help = "Mark a saved RAG eval run as a baseline for future comparisons"

    def add_arguments(self, parser):
        parser.add_argument("--dataset", choices=DATASETS, default="anssi")
        parser.add_argument("--run", default="latest", help="Run id or latest (default).")
        parser.add_argument(
            "--name", default=None, help="Baseline name (default: the dataset name)."
        )

    def handle(self, *args, **options):
        try:
            path = promote_baseline(options["run"], options["dataset"], options["name"])
        except FileNotFoundError as error:
            raise CommandError(str(error)) from error
        self.stdout.write(self.style.SUCCESS(f"Baseline written to {path}"))
