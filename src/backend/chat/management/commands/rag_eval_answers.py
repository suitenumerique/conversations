"""Judge the agent's answers to a sample of the ANSSI questions."""

import asyncio
import random

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError

from chat.rag_evals import anssi
from chat.rag_evals.answers import (
    answer_questions,
    build_attachments,
    judge_model_hrid,
    save_answers,
)
from chat.rag_evals.datasets import load_questions
from chat.rag_evals.indexing import load_state

DATASET = "anssi"
COLUMNS = ("searched", "found", "correct", "faithful", "memory_correct")


class Command(BaseCommand):
    """Answer questions with the real search and from memory, and judge the answers."""

    help = "Run the end-to-end RAG eval on a sample of questions (calls the agent and judge LLMs)"

    def add_arguments(self, parser):
        parser.add_argument("--questions", type=int, default=5, help="Size of the fixed sample.")
        parser.add_argument(
            "--extra",
            action="store_true",
            help="Ask the local no-answer and follow-up questions instead of ANSSI's.",
        )
        parser.add_argument("--index-name", default=DATASET)
        parser.add_argument("--model", default=settings.LLM_DEFAULT_MODEL_HRID)

    def handle(self, *args, **options):
        try:
            state = load_state(options["index_name"])
        except FileNotFoundError as error:
            raise CommandError(f"{error} (run make rag-eval-index first)") from error
        questions = load_questions(DATASET)
        if options["extra"]:
            try:
                questions = anssi.load_extra_questions(questions)
            except FileNotFoundError as error:
                raise CommandError(f"{error} (see chat/rag_evals/README.md)") from error
        sample = random.Random(0).sample(  # noqa: S311
            questions, min(options["questions"], len(questions))
        )
        guides = anssi.load_guides(anssi.source_file("jointure-nom-guide.csv"))
        results, failures = asyncio.run(
            answer_questions(
                sample, options["model"], state.collection_id, build_attachments(state, guides)
            )
        )

        for question_id, error in failures.items():
            self.stdout.write(f"Failed {question_id}: {type(error).__name__}: {error}")
        if not results:
            raise CommandError("Every question failed, nothing was saved")
        self.stdout.write(f"Model: {options['model']}, judge: {judge_model_hrid()}")
        if judge_model_hrid() == options["model"]:
            self.stdout.write(
                self.style.WARNING(
                    "Warning: the judge is the agent's model, set LLM_EVAL_JUDGE_MODEL_HRID"
                )
            )
        self.stdout.write(f"Saved {save_answers(results, options['model'], options['extra'])}")
        tokens = sum(r.input_tokens for r in results), sum(r.output_tokens for r in results)
        self.stdout.write(f"Agent tokens: {tokens[0]} in, {tokens[1]} out (judge not counted)")
        self.stdout.write(f"{'':15}" + "".join(f"{column:>16}" for column in ("n", *COLUMNS)))
        for group in [*sorted({result.type for result in results}), "all"]:
            rows = [result for result in results if group in ("all", result.type)]
            counts = [len(rows), *(sum(bool(getattr(r, c)) for r in rows) for c in COLUMNS)]
            self.stdout.write(f"{group:15}" + "".join(f"{count:>16}" for count in counts))
