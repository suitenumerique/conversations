"""Tests for the end-to-end answer eval."""

import json
from io import StringIO
from pathlib import Path

from django.core.management import call_command

import pytest
import respx
from httpx import Response
from pydantic_ai.exceptions import ModelHTTPError
from pydantic_ai.messages import ModelResponse, ToolCallPart
from pydantic_ai.models.function import DeltaToolCall, FunctionModel

from chat.agents import base
from chat.llm_configuration import LLModel, LLMProvider
from chat.management.commands import rag_eval_answers
from chat.rag_evals import anssi, answers, rewrite
from chat.rag_evals.indexing import IndexState

FIXTURES = Path(__file__).parent / "fixtures"
SEARCH_URL = "https://albert.api.etalab.gouv.fr/v1/search"


def _configuration(hrid):
    return LLModel(
        hrid=hrid,
        model_name=hrid,
        human_readable_name=hrid,
        provider=LLMProvider(
            hrid="openai", kind="openai", base_url="https://llm.test/v1", api_key="key"
        ),
        is_active=True,
        system_prompt="system prompt",
        tools=[],
    )


@pytest.fixture(name="judged")
def judged_fixture(settings, tmp_path, monkeypatch):
    """An agent that searches when it can, and a judge that fails answers from memory.

    Returns the prompts the judge received."""
    settings.LLM_CONFIGURATIONS = {hrid: _configuration(hrid) for hrid in ("agent", "judge")}
    settings.LLM_DEFAULT_MODEL_HRID = "agent"
    settings.LLM_EVAL_JUDGE_MODEL_HRID = "judge"
    monkeypatch.setattr(anssi, "SOURCE_DIR", FIXTURES)
    monkeypatch.setattr(answers, "DATA_DIR", tmp_path)
    monkeypatch.setattr(rewrite, "BACKOFF_SECONDS", 0)
    monkeypatch.setattr(
        rag_eval_answers,
        "load_state",
        lambda index_name: IndexState.model_construct(
            index_name=index_name, collection_id="7", documents={"GAUT": "70"}
        ),
    )
    prompts = []
    busy = [ModelHTTPError(503, "agent")]

    async def agent_model(messages, info):
        if busy:
            raise busy.pop()
        if not info.function_tools:
            yield "De mémoire"
        elif len(messages) == 1:
            # The only document listed, so its id is the only one to scope the search to.
            _, listing = messages[0].instructions.split("attached to this conversation:\n")
            (document,) = json.JSONDecoder().raw_decode(listing)[0]["documents"]
            assert document["title"].endswith(".pdf")
            arguments = json.dumps({"query": "q", "document_id": document["document_id"]})
            yield {0: DeltaToolCall("document_search_rag", arguments)}
        else:
            yield "Selon le guide"

    def judge_model(messages, info):
        prompt = str(messages[0].parts[-1].content)
        prompts.append(prompt)
        verdict = {"reason": "r", "pass": "De mémoire" not in prompt, "score": 1.0}
        return ModelResponse(parts=[ToolCallPart(info.output_tools[0].name, verdict)])

    models = {
        "agent": FunctionModel(stream_function=agent_model),
        "judge": FunctionModel(judge_model),
    }
    monkeypatch.setattr(base, "prepare_custom_model", lambda config: models[config.hrid])
    monkeypatch.setattr(answers, "prepare_custom_model", lambda config: models[config.hrid])
    return prompts


@respx.mock
def test_answers_are_judged_with_the_documents_and_from_memory(judged, tmp_path):
    """The agent sees the indexed documents and searches one with the real tool; its answer is
    judged for correctness and faithfulness to the chunks, the one from memory for correctness."""
    search = respx.post(SEARCH_URL).mock(
        return_value=Response(
            200,
            json={
                "data": [
                    {
                        "method": "semantic",
                        "chunk": {
                            "id": 1,
                            "content": "Texte du guide",
                            "metadata": {"document_name": "GAUT"},
                        },
                        "score": 0.8,
                    }
                ],
                "usage": {"prompt_tokens": 1, "completion_tokens": 0},
            },
        )
    )
    out = StringIO()

    call_command("rag_eval_answers", "--questions", "2", stdout=out)

    payload = json.loads(search.calls[0].request.content)
    assert (payload["collection_ids"], payload["document_ids"]) == ([7], [70])
    assert len(search.calls) == 2
    assert len(judged) == 6
    assert sum("Texte du guide" in prompt for prompt in judged) == 2
    assert out.getvalue().splitlines()[-1].split()[:6] == ["all", "2", "2", "2", "2", "0"]
    saved = json.loads((tmp_path / "answers" / "agent.json").read_text())
    assert [answer["answer"] for answer in saved] == ["Selon le guide"] * 2
    assert saved[0]["memory_answer"] == "De mémoire"
