"""Measure document retrieval on the ANSSI Q/A set and compare it to a baseline."""

from django.core.management.base import BaseCommand, CommandError

from chat.rag_evals import storage
from chat.rag_evals.compare import IncomparableRunsError, compare_runs
from chat.rag_evals.datasets import DATASETS, load_questions
from chat.rag_evals.indexing import load_state
from chat.rag_evals.metrics import KS
from chat.rag_evals.search import (
    EvalAlbertRagBackend,
    EvalCollectionMissingError,
    SearchConfig,
    retrieve,
)

COLUMNS = ("n", *(f"hit@{k}" for k in KS), "mrr", "empty_rate")


class Command(BaseCommand):
    """Run the retrieval eval against the indexed eval collection."""

    help = "Run the RAG retrieval eval (doc-level hit@k, MRR, latency)"

    def add_arguments(self, parser):
        parser.add_argument("--dataset", choices=DATASETS, default="anssi")
        parser.add_argument(
            "--index-name", default=None, help="Index to search (default: the dataset name)."
        )
        parser.add_argument("--method", choices=["semantic", "lexical", "hybrid"], default=None)
        parser.add_argument("--limit", type=int, default=20)
        threshold = parser.add_mutually_exclusive_group()
        threshold.add_argument("--score-threshold", type=float, default=0.6)
        threshold.add_argument("--no-score-threshold", action="store_true")
        parser.add_argument("--save", action="store_true", help="Save the run under runs/.")
        parser.add_argument("--comment", default=None)
        parser.add_argument(
            "--against",
            default=None,
            help="Run to compare with (default: baseline:<dataset> when it exists).",
        )

    def handle(self, *args, **options):
        dataset = options["dataset"]
        config = SearchConfig(
            method=options["method"],
            limit=options["limit"],
            score_threshold=None if options["no_score_threshold"] else options["score_threshold"],
        )
        try:
            state = load_state(options["index_name"] or dataset)
            questions = load_questions(dataset)
            results = retrieve(EvalAlbertRagBackend(state.collection_id, config), questions)
        except FileNotFoundError as error:
            raise CommandError(
                f"{error} (copy the source CSVs, then make rag-eval-index)"
            ) from error
        except EvalCollectionMissingError as error:
            raise CommandError(str(error)) from error

        record = storage.build_run_record(
            results=results,
            config=config,
            state=state,
            dataset=dataset,
            comment=options["comment"],
        )
        # Resolve the reference before saving, so `--against latest` is the previous run.
        reference_ref = options["against"] or f"baseline:{dataset}"
        try:
            reference = storage.load_run(reference_ref, dataset)
        except FileNotFoundError as error:
            if options["against"]:
                raise CommandError(str(error)) from error
            reference = None

        self.stdout.write(f"\nDataset: {dataset}")
        self._print_metrics(config, record["metrics"])
        if options["save"]:
            self.stdout.write(f"Saved {storage.save_run(record)}")
        if reference is not None:
            self._print_comparison(reference_ref, reference, record)

    def _print_metrics(self, config, metrics):
        self.stdout.write(f"Search config: {config.label()}")
        self.stdout.write(f"{'':10}" + "".join(f"{column:>11}" for column in COLUMNS))
        for group, values in metrics.items():
            row = "".join(f"{values[column]:>11.3f}" for column in COLUMNS[1:])
            self.stdout.write(f"{group:10}{values['n']:>11}{row}")
        self.stdout.write(
            f"Latency p50 {metrics['all']['latency_p50_ms']:.0f} ms, "
            f"p95 {metrics['all']['latency_p95_ms']:.0f} ms"
        )

    def _print_comparison(self, reference_ref, reference, record):
        try:
            comparison = compare_runs(reference, record)
        except IncomparableRunsError as error:
            raise CommandError(str(error)) from error

        self.stdout.write(f"\nDelta vs {reference_ref} (* = p < 0.05, paired permutation test)")
        for group, deltas in comparison.deltas.items():
            cells = []
            for name in COLUMNS[1:]:
                marker = "*" if group == "all" and comparison.significant.get(name) else ""
                cells.append(f"{deltas[name]:>+10.3f}{marker or ' '}")
            self.stdout.write(f"{group:10}{'':11}{''.join(cells)}")
        for warning in comparison.warnings:
            self.stdout.write(self.style.WARNING(f"Warning: {warning}"))
