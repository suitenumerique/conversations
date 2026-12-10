"""Run the agent on a Q/A set as production does, score it, and compare it to a baseline."""

import asyncio
import random

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError

from chat.rag_evals import storage
from chat.rag_evals.agent_run import (
    build_attachments,
    judge_model_hrid,
    run_questions,
    save_answers,
    to_question_result,
)
from chat.rag_evals.compare import IncomparableRunsError, compare_runs
from chat.rag_evals.datasets import DATASETS, file_names, load_questions
from chat.rag_evals.indexing import load_state
from chat.rag_evals.passages import load_gold_passages
from chat.rag_evals.search import EvalCollectionMissingError

RETRIEVAL_COLUMNS = (
    "n",
    "hit@1",
    "hit@4",
    "found",
    "mrr",
    "empty_rate",
    "no_search",
    "n_passage",
    "passage@4",
    "passage_found",
)
NOT_COLUMNS = ("latency_p50_ms", "latency_p95_ms")


def _sample(questions: list, size: int | None) -> list:
    if size is None:
        return questions
    return random.Random(0).sample(questions, min(size, len(questions)))  # noqa: S311


def _columns(metrics: dict) -> list[str]:
    """The retrieval columns, then the verdicts of the run's questions."""
    names = {name: None for group in metrics.values() for name in group}
    verdicts = [name for name in names if name not in (*RETRIEVAL_COLUMNS, *NOT_COLUMNS)]
    return [*RETRIEVAL_COLUMNS, *verdicts]


class Command(BaseCommand):
    """Run the RAG eval against the indexed eval collection."""

    help = "Run the RAG eval: the agent answers, its searches and answers are scored"

    def add_arguments(self, parser):
        parser.add_argument("--dataset", choices=DATASETS, default="anssi")
        parser.add_argument(
            "--questions", type=int, default=None, help="Size of a fixed sample (default: all)."
        )
        parser.add_argument(
            "--index-name", default=None, help="Index to search (default: the dataset name)."
        )
        parser.add_argument("--save", action="store_true", help="Save the run under runs/.")
        parser.add_argument("--comment", default=None)
        parser.add_argument(
            "--against",
            default=None,
            help="Run to compare with (default: baseline:<dataset> when it exists).",
        )

    def handle(self, *args, **options):
        dataset = options["dataset"]
        index_name = options["index_name"] or dataset
        try:
            state = load_state(index_name)
            questions = _sample(load_questions(dataset), options["questions"])
            gold_passages = (
                {} if dataset == "communes" else load_gold_passages(questions, index_name)
            )
        except FileNotFoundError as error:
            raise CommandError(
                f'{error} (run make rag-eval-index RAG_EVAL_ARGS="--dataset {dataset}" first, '
                "see chat/rag_evals/README.md)"
            ) from error

        # Before the paid questions, and before saving, so `--against latest` is the previous run.
        reference_ref = options["against"] or f"baseline:{dataset}"
        try:
            reference = storage.load_run(reference_ref, dataset)
        except FileNotFoundError as error:
            if options["against"]:
                raise CommandError(str(error)) from error
            reference = None

        attachments = build_attachments(state, file_names(dataset, state.documents))
        runs, failures = asyncio.run(
            run_questions(dataset, questions, state.collection_id, attachments)
        )
        for question_id, error in failures.items():
            if isinstance(error, EvalCollectionMissingError):
                raise CommandError(str(error)) from error
            self.stdout.write(f"Failed {question_id}: {type(error).__name__}: {error}")
        if not runs:
            raise CommandError("Every question failed, nothing was saved")

        record = storage.build_run_record(
            results=[to_question_result(run, gold_passages.get(run.question_id)) for run in runs],
            state=state,
            dataset=dataset,
            comment=options["comment"],
        )
        self._print_run(dataset, runs, save_answers(runs, dataset))
        columns = _columns(record["metrics"])
        self._print_metrics(columns, record["metrics"])
        if failures:
            # The run lacks questions, so it would not compare with its baseline.
            raise CommandError(
                f"{len(failures)} question{'s' * (len(failures) > 1)} failed, "
                "the run is not saved: run it again"
            )
        # Before saving: a run that fails an explicit comparison is not kept.
        if reference is not None:
            self._print_comparison(columns, reference_ref, reference, record, options["against"])
        if options["save"]:
            self.stdout.write(f"Saved {storage.save_run(record)}")

    def _print_run(self, dataset, runs, answers_path):
        model = settings.LLM_DEFAULT_MODEL_HRID
        self.stdout.write(f"\nDataset: {dataset}, model: {model}, judge: {judge_model_hrid()}")
        if dataset == "anssi" and judge_model_hrid() == model:
            self.stdout.write(
                self.style.WARNING(
                    "Warning: the judge is the agent's model, set LLM_EVAL_JUDGE_MODEL_HRID"
                )
            )
        tokens = sum(r.input_tokens for r in runs), sum(r.output_tokens for r in runs)
        self.stdout.write(f"Agent tokens: {tokens[0]} in, {tokens[1]} out (judge not counted)")
        self.stdout.write(f"Answers saved to {answers_path}")

    def _print_metrics(self, columns, metrics):
        self.stdout.write(f"{'':15}" + "".join(f"{column:>15}" for column in columns))
        for group, values in metrics.items():
            cells = (values.get(column, "-") for column in columns)
            row = "".join(f"{c:>15.3f}" if isinstance(c, float) else f"{c:>15}" for c in cells)
            self.stdout.write(f"{group:15}{row}")
        self.stdout.write(
            f"Latency p50 {metrics['all']['latency_p50_ms']:.0f} ms, "
            f"p95 {metrics['all']['latency_p95_ms']:.0f} ms"
        )

    def _print_comparison(self, columns, reference_ref, reference, record, asked):
        try:
            comparison = compare_runs(reference, record)
        except IncomparableRunsError as error:
            if asked:
                raise CommandError(str(error)) from error
            self.stdout.write(f"No comparison with {reference_ref}: {error}")
            return

        self.stdout.write(f"\nDelta vs {reference_ref} (* = p < 0.05, paired permutation test)")
        for group, deltas in comparison.deltas.items():
            cells = []
            for name in columns[1:]:
                marker = "*" if group == "all" and comparison.significant.get(name) else ""
                cells.append(
                    f"{deltas[name]:>+14.3f}{marker or ' '}" if name in deltas else " " * 15
                )
            self.stdout.write(f"{group:15}{'':15}{''.join(cells)}")
        for warning in comparison.warnings:
            self.stdout.write(self.style.WARNING(f"Warning: {warning}"))
