"""Index a dataset's documents into a persistent Albert collection for the RAG eval."""

from pathlib import Path

from django.core.management.base import BaseCommand, CommandError

from chat.rag_evals.dataset import EXAMPLE, DatasetError, load_dataset
from chat.rag_evals.indexing import index_dataset


class Command(BaseCommand):
    """Parse and store each document of a dataset once."""

    help = "Index a RAG eval dataset into a new Albert collection"

    def add_arguments(self, parser):
        parser.add_argument(
            "--dataset", type=Path, default=EXAMPLE, help="Dataset folder (default: the example)."
        )
        parser.add_argument(
            "--index-name", default=None, help="Name of the new index (default: the dataset name)."
        )

    def handle(self, *args, **options):
        try:
            dataset = load_dataset(options["dataset"])
            state = index_dataset(dataset, options["index_name"] or dataset.name)
        except (DatasetError, FileExistsError, ValueError) as error:
            raise CommandError(str(error)) from error
        self.stdout.write(
            self.style.SUCCESS(
                f"Indexed {len(state.documents)} documents into collection {state.collection_id}"
            )
        )
