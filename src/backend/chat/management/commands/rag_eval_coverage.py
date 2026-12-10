"""Measure how many documents the summary tool covers."""

import asyncio

from django.conf import settings
from django.core.management.base import BaseCommand

from chat.rag_evals.coverage import build_documents, run_coverage

STAGES = ("after_chunks", "named", "in_summary", "attributed")
COSTS = ("requests", "input_tokens", "output_tokens")


class Command(BaseCommand):
    """Summarize synthetic documents and count the ones left at each stage."""

    help = "Run the summary coverage eval on synthetic documents (calls the summarization LLM)"

    def add_arguments(self, parser):
        parser.add_argument("--documents", type=int, default=10, choices=(10, 50, 100, 380))
        parser.add_argument("--runs", type=int, default=1)

    def handle(self, *args, **options):
        documents = build_documents(options["documents"])
        self.stdout.write(f"Model: {settings.LLM_SUMMARIZATION_MODEL_HRID}")
        self.stdout.write(f"Documents: {len(documents)}")
        self.stdout.write(
            "".join(f"{column:>14}" for column in (*STAGES, *COSTS, "seconds", "error"))
        )
        for _ in range(options["runs"]):
            run = asyncio.run(run_coverage(documents))
            stages = ["-" if getattr(run, s) is None else getattr(run, s) for s in STAGES]
            costs = [getattr(run.usage, cost) for cost in COSTS]
            self.stdout.write(
                "".join(f"{value:>14}" for value in (*stages, *costs, f"{run.seconds:.0f}"))
                + f"  {run.error or '-'}"
            )
