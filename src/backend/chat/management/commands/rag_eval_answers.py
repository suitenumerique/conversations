"""Judge or score the agent's answers to a sample of an eval dataset's questions."""

import asyncio
import random

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError

from chat.rag_evals import anssi, communes
from chat.rag_evals.answers import (
    answer_communes,
    answer_questions,
    build_attachments,
    judge_model_hrid,
    save_answers,
)
from chat.rag_evals.datasets import load_questions
from chat.rag_evals.indexing import load_state

DATASETS = ("anssi", "communes")
COLUMNS = ("searched", "found", "correct", "faithful", "memory_correct")


def _sample(questions: list, size: int) -> list:
    return random.Random(0).sample(questions, min(size, len(questions)))  # noqa: S311


class Command(BaseCommand):
    """Answer questions with the real search, and judge or score the answers."""

    help = "Run the end-to-end RAG eval on a sample of questions (calls the agent and judge LLMs)"

    def add_arguments(self, parser):
        parser.add_argument("--dataset", choices=DATASETS, default="anssi")
        parser.add_argument("--questions", type=int, default=5, help="Size of the fixed sample.")
        parser.add_argument(
            "--extra",
            action="store_true",
            help="Ask the local no-answer and follow-up questions instead of ANSSI's.",
        )
        parser.add_argument(
            "--index-name", default=None, help="Index to search (default: the dataset name)."
        )
        parser.add_argument("--model", default=settings.LLM_DEFAULT_MODEL_HRID)

    def handle(self, *args, **options):
        dataset = options["dataset"]
        if options["extra"] and dataset != "anssi":
            raise CommandError("--extra only applies to the anssi dataset")
        try:
            state = load_state(options["index_name"] or dataset)
        except FileNotFoundError as error:
            raise CommandError(
                f'{error} (run make rag-eval-index RAG_EVAL_ARGS="--dataset {dataset}" first)'
            ) from error

        if dataset == "communes":
            file_names = {document.name: document.name for document in communes.documents()}
            results, failures = asyncio.run(
                answer_communes(
                    _sample(communes.load_questions(), options["questions"]),
                    options["model"],
                    state.collection_id,
                    build_attachments(state, file_names),
                )
            )
        else:
            results, failures = self._answer_anssi(options, state)

        for question_id, error in failures.items():
            self.stdout.write(f"Failed {question_id}: {type(error).__name__}: {error}")
        if not results:
            raise CommandError("Every question failed, nothing was saved")
        saved = save_answers(results, options["model"], dataset, options["extra"])
        tokens = sum(r.input_tokens for r in results), sum(r.output_tokens for r in results)
        if dataset == "communes":
            self.stdout.write(f"Model: {options['model']}")
            self.stdout.write(f"Saved {saved}")
            self.stdout.write(f"Agent tokens: {tokens[0]} in, {tokens[1]} out")
            self._print_scores(results)
            return
        self.stdout.write(f"Model: {options['model']}, judge: {judge_model_hrid()}")
        if judge_model_hrid() == options["model"]:
            self.stdout.write(
                self.style.WARNING(
                    "Warning: the judge is the agent's model, set LLM_EVAL_JUDGE_MODEL_HRID"
                )
            )
        self.stdout.write(f"Saved {saved}")
        self.stdout.write(f"Agent tokens: {tokens[0]} in, {tokens[1]} out (judge not counted)")
        self.stdout.write(f"{'':15}" + "".join(f"{column:>16}" for column in ("n", *COLUMNS)))
        for group in [*sorted({result.type for result in results}), "all"]:
            rows = [result for result in results if group in ("all", result.type)]
            counts = [len(rows), *(sum(bool(getattr(r, c)) for r in rows) for c in COLUMNS)]
            self.stdout.write(f"{group:15}" + "".join(f"{count:>16}" for count in counts))

    @staticmethod
    def _answer_anssi(options, state):
        questions = load_questions("anssi")
        if options["extra"]:
            try:
                questions = anssi.load_extra_questions(questions)
            except FileNotFoundError as error:
                raise CommandError(f"{error} (see chat/rag_evals/README.md)") from error
        guides = anssi.load_guides(anssi.source_file("jointure-nom-guide.csv"))
        file_names = {guide.ref: guide.url.rsplit("/", 1)[-1] for guide in guides}
        return asyncio.run(
            answer_questions(
                _sample(questions, options["questions"]),
                options["model"],
                state.collection_id,
                build_attachments(state, file_names),
            )
        )

    def _print_scores(self, results):
        """Per type, the number of questions and of those passing each of its checks."""
        for kind, checks in communes.SCORES.items():
            rows = [result for result in results if result.type == kind]
            if rows:
                counts = "".join(
                    f"  {check} {sum(r.scores[check] for r in rows)}" for check in checks
                )
                self.stdout.write(f"{kind:15}n {len(rows)}{counts}")
