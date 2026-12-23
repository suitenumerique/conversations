"""Run the agent, or its search alone, on a Q/A set as production does, and score it."""

import asyncio
import random
from pathlib import Path

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError

from chat.rag_evals import storage
from chat.rag_evals.agent_run import (
    EvalCollectionMissingError,
    build_attachments,
    judge_model_hrid,
    run_questions,
    save_answers,
    to_question_result,
)
from chat.rag_evals.dataset import EXAMPLE, DatasetError, load_dataset
from chat.rag_evals.indexing import document_digests, load_state
from chat.rag_evals.metrics import ks
from chat.rag_evals.retrieval_run import search_questions
from chat.rag_evals.search import fetch_model_ids
from chat.rag_evals.spans import load_spans

NOT_COLUMNS = ("latency_p50_ms", "latency_p95_ms")
# Columns of an agent run only: a retrieval-only run has no answer and one search.
AGENT_COLUMNS = (*storage.MULTI_SEARCH_METRICS, "correct_without_span")


def _retrieval_columns() -> list[str]:
    return ["n", *(f"hit@{k}" for k in ks()), "found", "mrr", "empty_rate", "no_search"]


def _span_columns() -> list[str]:
    return [
        "parsed",
        *(f"span_recall@{k}" for k in ks()),
        "span_recall",
        "span_mrr",
        "relevant_score",
        "irrelevant_score",
        "correct_without_span",
    ]


def _sample(questions: list, size: int | None) -> list:
    if size is None:
        return questions
    return random.Random(0).sample(questions, min(size, len(questions)))  # noqa: S311


def _columns(metrics: dict) -> list[str]:
    """The retrieval columns, then the verdicts of the run's questions."""
    names = {name: None for group in metrics.values() for name in group}
    others = (*_retrieval_columns(), *_span_columns(), *NOT_COLUMNS)
    verdicts = [name for name in names if name not in others]
    return [*_retrieval_columns(), *verdicts]


class Command(BaseCommand):
    """Run the RAG eval against the indexed eval collection."""

    help = "Run the RAG eval: the agent answers, its searches and answers are scored"

    def add_arguments(self, parser):
        parser.add_argument(
            "--dataset", type=Path, default=EXAMPLE, help="Dataset folder (default: the example)."
        )
        parser.add_argument(
            "--questions", type=int, default=None, help="Size of a fixed sample (default: all)."
        )
        parser.add_argument(
            "--index-name", default=None, help="Index to search (default: the dataset name)."
        )
        parser.add_argument(
            "--save", action="store_true", help="Save the run under the dataset's output/runs/."
        )
        parser.add_argument("--comment", default=None)
        parser.add_argument(
            "--retrieval-only",
            action="store_true",
            help="Send each question as is to the search and score the chunks: no agent, no LLM.",
        )

    def handle(self, *args, **options):
        dataset, state, spans = self._load(options)
        # Before any paid call: Albert failing here would lose the answers.
        albert_models = fetch_model_ids()
        questions = _sample(dataset.questions, options["questions"])
        retrieval_only = options["retrieval_only"]
        if retrieval_only:
            questions = self._with_document(questions)
            run = search_questions(questions, state.collection_id, spans, self._progress)
        else:
            attachments = build_attachments(state)
            run = run_questions(questions, state.collection_id, attachments, self._progress)
        runs, failures = asyncio.run(run)
        lost = [e for e in failures.values() if isinstance(e, EvalCollectionMissingError)]
        if lost:
            if runs and not retrieval_only:
                self.stdout.write(f"Answers saved to {save_answers(runs, dataset)}")
            raise CommandError(str(lost[0])) from lost[0]
        for question_id, error in failures.items():
            self.stdout.write(f"Failed {question_id}: {type(error).__name__}: {error}")
        if not runs:
            raise CommandError("Every question failed, nothing was saved")

        record = storage.build_run_record(
            mode="retrieval" if retrieval_only else "agent",
            results=runs
            if retrieval_only
            else [to_question_result(run, spans.get(run.question_id)) for run in runs],
            state=state,
            dataset=dataset,
            albert_models=albert_models,
            comment=options["comment"],
        )
        if retrieval_only:
            self.stdout.write(f"\nDataset: {dataset.name}, retrieval only")
        else:
            self._print_run(dataset.name, runs, save_answers(runs, dataset))
        self._print_scores(record["metrics"], AGENT_COLUMNS if retrieval_only else ())
        if failures:
            # The run lacks questions, so its scores are not those of the dataset.
            raise CommandError(
                f"{len(failures)} question{'s' * (len(failures) > 1)} failed, "
                "the run is not saved: run it again"
            )
        if options["save"]:
            self.stdout.write(f"Saved {storage.save_run(record, dataset.output_dir / 'runs')}")

    def _load(self, options):
        """The dataset, its index and its expected spans, checked to match each other."""
        try:
            dataset = load_dataset(options["dataset"])
        except DatasetError as error:
            raise CommandError(str(error)) from error
        if dataset.unknown_fields:
            fields = ", ".join(sorted(dataset.unknown_fields))
            self.stdout.write(self.style.WARNING(f"Unknown question fields, ignored: {fields}"))
        index_name = options["index_name"] or dataset.name
        try:
            state = load_state(dataset, index_name)
            spans = load_spans(dataset.questions, dataset.output_dir / "parsed" / index_name)
        except FileNotFoundError as error:
            raise CommandError(f"{error}: run make rag-eval-index first") from error
        except ValueError as error:
            raise CommandError(str(error)) from error
        # Before any paid call: the index must hold the documents as they are now.
        digests = document_digests(dataset.documents_dir)
        if changed := sorted({name for name, _ in digests.items() ^ state.digests.items()}):
            raise CommandError(
                f"Changed since indexing: {', '.join(changed)}. Index the dataset again with "
                "make rag-eval-index, under another --index-name"
            )
        return dataset, state, spans

    def _with_document(self, questions):
        """The questions with a gold document: the search alone has nothing else to score."""
        kept = [question for question in questions if question.document]
        if skipped := len(questions) - len(kept):
            self.stdout.write(f"{skipped} question{'s' * (skipped > 1)} without a document skipped")
        if not kept:
            raise CommandError("No question has a document: there is no retrieval to score")
        return kept

    def _progress(self, line):
        # Shown as it happens, not when Docker's output buffer fills.
        self.stdout.write(line)
        self.stdout.flush()

    def _print_run(self, dataset, runs, answers_path):
        model = settings.LLM_DEFAULT_MODEL_HRID
        self.stdout.write(f"\nDataset: {dataset}, model: {model}, judge: {judge_model_hrid()}")
        if judge_model_hrid() == model:
            self.stdout.write(
                self.style.WARNING(
                    "Warning: the judge is the agent's model, set LLM_EVAL_JUDGE_MODEL_HRID"
                )
            )
        tokens = sum(r.input_tokens for r in runs), sum(r.output_tokens for r in runs)
        self.stdout.write(f"Agent tokens: {tokens[0]} in, {tokens[1]} out (judge not counted)")
        self.stdout.write(f"Answers saved to {answers_path}")

    def _print_scores(self, metrics, left_out):
        columns = [column for column in _columns(metrics) if column not in left_out]
        self._print_metrics(columns, metrics)
        if "parsed" in metrics["all"]:
            self.stdout.write("\nExpected spans:")
            columns = [column for column in _span_columns() if column not in left_out]
            self._print_metrics(columns, metrics, latency=False)

    def _print_metrics(self, columns, metrics, latency=True):
        widths = [max(15, len(column) + 1) for column in columns]
        header = "".join(f"{column:>{w}}" for column, w in zip(columns, widths, strict=True))
        self.stdout.write(f"{'':15}{header}")
        for group, values in metrics.items():
            cells = zip((values.get(column, "-") for column in columns), widths, strict=True)
            row = "".join(f"{c:>{w}.3f}" if isinstance(c, float) else f"{c:>{w}}" for c, w in cells)
            self.stdout.write(f"{group:15}{row}")
        if latency:
            self.stdout.write(
                f"Latency p50 {metrics['all']['latency_p50_ms']:.0f} ms, "
                f"p95 {metrics['all']['latency_p95_ms']:.0f} ms"
            )
