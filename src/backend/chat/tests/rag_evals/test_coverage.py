"""Tests for the summary coverage eval."""

from io import StringIO

from django.core.management import call_command

from pydantic_ai import Agent
from pydantic_ai.exceptions import ModelHTTPError
from pydantic_ai.messages import ModelResponse, TextPart
from pydantic_ai.models.function import FunctionModel

from chat.rag_evals.coverage import build_documents
from chat.tools import document_summarize


def _run(monkeypatch, answer):
    """The figures the command prints when the LLM replies `answer(prompt)`."""

    def model(messages, _info):
        return ModelResponse(parts=[TextPart(answer(messages[0].parts[-1].content))])

    monkeypatch.setattr(
        document_summarize, "SummarizationAgent", lambda: Agent(FunctionModel(model))
    )
    out = StringIO()
    call_command("rag_eval_coverage", stdout=out)
    return out.getvalue().splitlines()[-1].split()


def test_coverage_counts_the_documents_left_at_each_stage(monkeypatch):
    """The chunk stage loses one budget, the merge another, and two budgets are swapped."""
    documents = build_documents(10)
    assert documents == build_documents(10)
    assert len({d.commune for d in build_documents(380)}) == 380

    def answer(prompt):
        if not prompt.startswith("Produce a coherent synthesis"):
            return "Un résumé." if documents[0].commune in prompt else prompt
        amounts = [d.amount for d in documents]
        amounts[2], amounts[3] = amounts[3], amounts[2]
        return "\n".join(
            f"| {d.commune} | {amount:,} € |".replace(",", " ")
            for d, amount in list(zip(documents, amounts, strict=True))[2:]
        )

    after_chunks, named, in_summary, attributed, requests, *_, error = _run(monkeypatch, answer)

    assert (after_chunks, named, in_summary, attributed) == ("9", "8", "8", "6")
    assert (requests, error) == ("11", "-")


def test_coverage_reports_a_failed_summary(monkeypatch):
    """A failed stage is named by its cause, with no figure for what was not reached."""

    def answer(_prompt):
        raise ModelHTTPError(503, "eval")

    *stages, _requests, _input, _output, _seconds, error = _run(monkeypatch, answer)

    assert (stages, error) == (["-"] * 4, "ModelHTTPError")
