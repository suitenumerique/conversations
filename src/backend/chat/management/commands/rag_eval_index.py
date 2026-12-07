"""Index a dataset's documents into a persistent Albert collection for the RAG eval."""

from django.core.management.base import BaseCommand, CommandError

from chat.rag_evals.datasets import INDEXED_DATASETS, document_loader
from chat.rag_evals.indexing import index_corpus


class Command(BaseCommand):
    """Download, parse and store each document of a dataset once."""

    help = "Index the RAG eval corpus into a new Albert collection"

    def add_arguments(self, parser):
        parser.add_argument("--dataset", choices=INDEXED_DATASETS, default="anssi")
        parser.add_argument(
            "--index-name", default=None, help="Name of the new index (default: the dataset name)."
        )

    def handle(self, *args, **options):
        try:
            load_documents, parser = document_loader(options["dataset"])
            state = index_corpus(
                options["index_name"] or options["dataset"], load_documents, parser
            )
        except (FileExistsError, FileNotFoundError, ValueError) as error:
            raise CommandError(str(error)) from error
        self.stdout.write(
            self.style.SUCCESS(
                f"Indexed {len(state.documents)} documents into collection {state.collection_id}"
            )
        )
