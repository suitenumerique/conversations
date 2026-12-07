"""Tests for the end-to-end answer eval."""

import json
from io import StringIO
from pathlib import Path

from django.core.management import CommandError, call_command

import pytest
import respx
from httpx import Response
from pydantic_ai.exceptions import ModelHTTPError
from pydantic_ai.messages import ModelResponse, ToolCallPart, UserPromptPart
from pydantic_ai.models.function import DeltaToolCall, FunctionModel

from chat.agents import base
from chat.llm_configuration import LLModel, LLMProvider
from chat.management.commands import rag_eval_answers
from chat.rag_evals import anssi, answers, communes, rewrite
from chat.rag_evals.indexing import IndexState

FIXTURES = Path(__file__).parent / "fixtures"


def _saved_run(tmp_path):
    """The only run saved for the agent model."""
    (path,) = (tmp_path / "answers" / "agent").glob("*.json")
    return json.loads(path.read_text())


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


def _mock_search():
    """Albert returns one chunk of GAUT for every search."""
    return respx.post(SEARCH_URL).mock(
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
        if messages[0].parts[-1].content == "Panne ?":
            raise ModelHTTPError(500, "agent")
        if not info.function_tools:
            yield "De mémoire"
        elif isinstance(messages[-1].parts[-1], UserPromptPart):
            # The only document listed, so its id is the only one to scope the search to.
            _, listing = messages[-1].instructions.split("attached to this conversation:\n")
            (document,) = json.JSONDecoder().raw_decode(listing)[0]["documents"]
            assert document["title"].endswith(".pdf")
            # Every user message, so the saved query shows whether the history was sent.
            query = " / ".join(
                part.content
                for message in messages
                for part in message.parts
                if isinstance(part, UserPromptPart)
            )
            arguments = json.dumps({"query": query, "document_id": document["document_id"]})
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
    judged for correctness and faithfulness to the chunks, the one from memory for correctness.
    The run is saved with the models that answered and judged."""
    search = _mock_search()
    out = StringIO()

    call_command("rag_eval_answers", "--questions", "2", stdout=out)

    payload = json.loads(search.calls[0].request.content)
    assert (payload["collection_ids"], payload["document_ids"]) == ([7], [70])
    assert len(search.calls) == 2
    assert len(judged) == 6
    assert sum("Texte du guide" in prompt for prompt in judged) == 2
    # One of the two questions is about GHYG, which the search does not return.
    assert out.getvalue().splitlines()[-1].split()[:7] == ["all", "2", "2", "1", "2", "2", "0"]
    run = _saved_run(tmp_path)
    assert (run["model"], run["judge"], run["extra"]) == ("agent", "judge", False)
    assert run["dataset"] == "anssi"
    assert [answer["answer"] for answer in run["results"]] == ["Selon le guide"] * 2
    assert run["results"][0]["memory_answer"] == "De mémoire"
    assert "judge is the agent" not in out.getvalue()


@respx.mock
def test_extra_questions_judge_refusals_and_follow_ups(judged, tmp_path, monkeypatch):
    """A question the guides don't cover is judged on saying so, with no answer from memory.
    A follow-up comes after the previous question, and is judged on its target's answer and
    faithful to the chunks or the previous answer. A question that fails is reported, and the
    others are still saved. Judging with the agent's model is warned about."""
    _mock_search()
    monkeypatch.setattr(anssi, "DATA_DIR", tmp_path)
    (tmp_path / "questions").mkdir()
    (tmp_path / "questions" / "anssi.json").write_text(
        json.dumps(
            {
                "no_answer": [
                    {"id": "N1", "text": "Hors sujet ?"},
                    {"id": "N2", "text": "Panne ?"},
                ],
                "follow_up": [
                    {"id": "F1", "previous": "GAUT.Q.1", "target": "GAUT.Q.2", "text": "Et lui ?"}
                ],
            }
        )
    )
    out = StringIO()

    monkeypatch.setattr(rag_eval_answers, "judge_model_hrid", lambda: "agent")
    call_command("rag_eval_answers", "--extra", "--questions", "3", stdout=out)

    assert "judge is the agent" in out.getvalue()
    results = _saved_run(tmp_path)["results"]
    saved = {result["question_id"]: result for result in results}
    assert set(saved) == {"N1", "F1"}
    assert "Failed N2: ModelHTTPError" in out.getvalue()
    assert (saved["N1"]["type"], saved["N1"]["memory_answer"]) == ("no_answer", None)
    assert (saved["F1"]["type"], saved["F1"]["memory_answer"]) == ("follow_up", "De mémoire")
    assert (saved["F1"]["queries"], saved["F1"]["found"], saved["N1"]["found"]) == (
        ["Qu'est-ce qu'un facteur ? / Et lui ?"],
        True,
        False,
    )
    # N1: correct, faithful; F1: correct, from memory, faithful.
    assert len(judged) == 5
    assert any(answers.NO_ANSWER_RUBRIC in prompt for prompt in judged)
    (faithful,) = [p for p in judged if answers.FAITHFUL_RUBRIC in p and "Et lui" in p]
    assert "Un facteur est un élément." in faithful


def _millions(amount):
    return f"{amount / 1_000_000:.2f} M€".replace(".", ",")


@respx.mock
def test_communes_answers_are_scored_without_a_judge(judged, tmp_path, monkeypatch):
    """Every file is listed; a question naming a file is searched in that file only. Each
    question is scored on its type's checks, with no judge and no answer from memory. A missing
    index names the command that builds it."""
    corpus = communes.documents()
    ids = {document.name: str(100 + index) for index, document in enumerate(corpus)}
    by_id = {rag_id: document for document, rag_id in zip(corpus, ids.values(), strict=True)}
    monkeypatch.setattr(
        rag_eval_answers,
        "load_state",
        lambda index_name: IndexState.model_construct(
            index_name=index_name, collection_id="7", documents=ids
        ),
    )

    def search(request):
        """Albert returns the text of the document the search is restricted to, if any."""
        document_ids = json.loads(request.content).get("document_ids") or []
        data = [
            {
                "method": "semantic",
                "chunk": {
                    "id": 1,
                    "content": by_id[str(rag_id)].text,
                    "metadata": {"document_name": by_id[str(rag_id)].name},
                },
                "score": 0.8,
            }
            for rag_id in document_ids
        ]
        return Response(200, json={"data": data, "usage": {"prompt_tokens": 1}})

    respx.post(SEARCH_URL).mock(side_effect=search)

    async def agent_model(messages, _info):
        question = messages[0].parts[-1].content
        named = [d for d in corpus if d.name in question or d.commune in question]
        if isinstance(messages[-1].parts[-1], UserPromptPart):
            _, listing = messages[-1].instructions.split("attached to this conversation:\n")
            listed = json.JSONDecoder().raw_decode(listing)[0]["documents"]
            assert len(listed) == len(corpus)
            arguments = {"query": question}
            scoped = [doc["document_id"] for doc in listed if doc["title"] in question]
            if scoped:
                arguments["document_id"] = scoped[0]
            yield {0: DeltaToolCall("document_search_rag", json.dumps(arguments))}
        else:
            yield " ; ".join(f"{d.commune} : {_millions(d.amount)}" for d in named)

    monkeypatch.setattr(
        base, "prepare_custom_model", lambda _config: FunctionModel(stream_function=agent_model)
    )
    out = StringIO()

    call_command("rag_eval_answers", "--dataset", "communes", "--questions", "6", stdout=out)

    assert judged == []
    run = _saved_run(tmp_path)
    assert (run["dataset"], run["extra"]) == ("communes", False)
    results = {result["question_id"]: result for result in run["results"]}
    assert {r["type"] for r in results.values()} == set(communes.SCORES)
    for result in results.values():
        assert tuple(result["scores"]) == communes.SCORES[result["type"]]
    scoped = results["scoped-03"]
    assert scoped["scores"] == {"right_document": True, "correct": True, "no_foreign": True}
    assert len(scoped["document_ids"]) == 1 and scoped["document_ids"][0] is not None
    # Unscoped searches return nothing here, and the agent answers each budget rounded.
    assert results["list-24"]["scores"] == {"all_found": False, "all_attributed": True}
    assert results["derived-05"]["scores"] == {"result": False, "ingredients": True}
    assert "scoped" in out.getvalue() and "right_document" in out.getvalue()

    with pytest.raises(CommandError, match="--extra"):
        call_command("rag_eval_answers", "--dataset", "communes", "--extra", stdout=StringIO())

    def missing(index_name):
        raise FileNotFoundError(index_name)

    monkeypatch.setattr(rag_eval_answers, "load_state", missing)
    with pytest.raises(CommandError, match='RAG_EVAL_ARGS="--dataset communes"'):
        call_command("rag_eval_answers", "--dataset", "communes", stdout=StringIO())
