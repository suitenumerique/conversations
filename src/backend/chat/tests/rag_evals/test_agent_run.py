"""Tests for the RAG eval run: the real agent answers, its searches and answers are scored."""

import asyncio
import json
from datetime import UTC, datetime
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
from chat.management.commands import rag_eval_run
from chat.rag_evals import agent_run, anssi, communes, service_public, storage
from chat.rag_evals.base import Question
from chat.rag_evals.indexing import IndexState
from chat.rag_evals.storage import load_run

FIXTURES = Path(__file__).parent / "fixtures"
SEARCH_URL = "https://albert.api.etalab.gouv.fr/v1/search"


def _saved_answers(tmp_path):
    """The only answers file saved for the agent model."""
    (path,) = (tmp_path / "answers" / "agent").glob("*.json")
    return json.loads(path.read_text())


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


def _chunk(document_name, content="Texte du guide"):
    return {
        "method": "semantic",
        "chunk": {"id": 1, "content": content, "metadata": {"document_name": document_name}},
        "score": 0.8,
    }


def _results(*chunks):
    return Response(200, json={"data": list(chunks), "usage": {"prompt_tokens": 1}})


def _mock_search():
    """Albert returns one chunk of GAUT for every search."""
    return respx.post(SEARCH_URL).mock(return_value=_results(_chunk("GAUT")))


def _state(documents):
    def load_state(index_name):
        return IndexState(
            index_name=index_name,
            collection_id="7",
            documents=documents,
            parser="chat.agent_rag.document_converter.parser.AlbertParser",
            indexed_at=datetime(2026, 11, 30, tzinfo=UTC),
            albert_models=["bge-m3"],
        )

    return load_state


def _listed_documents(messages):
    _, listing = messages[-1].instructions.split("attached to this conversation:\n")
    return json.JSONDecoder().raw_decode(listing)[0]["documents"]


def _use_agent(monkeypatch, models, agent_model):
    models["agent"] = FunctionModel(stream_function=agent_model)
    monkeypatch.setattr(base, "prepare_custom_model", lambda config: models[config.hrid])


@pytest.fixture(name="models")
def models_fixture(settings, tmp_path, monkeypatch):
    """An agent that searches the only listed document, and a judge that fails answers from
    memory. Answers and runs are written to tmp_path, and Albert's models are known.

    Returns the models by hrid, with the prompts the judge received under "prompts"."""
    settings.LLM_CONFIGURATIONS = {hrid: _configuration(hrid) for hrid in ("agent", "judge")}
    settings.LLM_DEFAULT_MODEL_HRID = "agent"
    settings.LLM_EVAL_JUDGE_MODEL_HRID = "judge"
    monkeypatch.setattr(anssi, "SOURCE_DIR", FIXTURES)
    monkeypatch.setattr(agent_run, "DATA_DIR", tmp_path)
    monkeypatch.setattr(agent_run, "BACKOFF_SECONDS", 0)
    monkeypatch.setattr(storage, "RUNS_DIR", tmp_path / "runs")
    monkeypatch.setattr(storage, "BASELINES_DIR", tmp_path / "baselines")
    monkeypatch.setattr(storage, "fetch_model_ids", lambda: ["bge-m3"])
    monkeypatch.setattr(rag_eval_run, "load_state", _state({"GAUT": "70"}))
    monkeypatch.setattr(rag_eval_run, "load_gold_passages", lambda _questions, _index: {})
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
            (document,) = _listed_documents(messages)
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

    models = {"judge": FunctionModel(judge_model), "prompts": prompts}
    _use_agent(monkeypatch, models, agent_model)
    monkeypatch.setattr(agent_run, "prepare_custom_model", lambda config: models[config.hrid])
    return models


@respx.mock
def test_a_run_scores_the_agents_searches_and_judges_its_answer(models, tmp_path, settings):
    """The agent searches the listed document with the production payload. Retrieval is scored
    on the chunks it got, its answer judged correct and faithful, the one from memory correct.
    The run records the settings and no answer text, which goes to the answers file."""
    search = _mock_search()
    out = StringIO()

    call_command("rag_eval_run", "--questions", "2", "--save", stdout=out)

    payload = json.loads(search.calls[0].request.content)
    assert (payload["collection_ids"], payload["document_ids"]) == ([7], [70])
    assert (payload["limit"], payload["score_threshold"]) == (4, 0.6)
    assert len(search.calls) == 2
    assert len(models["prompts"]) == 6
    run = load_run("latest", "anssi")
    assert "search_config" not in run
    assert run["settings"]["RAG_SEARCH_RESULTS_COUNT"] == 4
    assert run["settings"]["LLM_DEFAULT_MODEL_HRID"] == "agent"
    # One of the two questions is about GHYG, which the search does not return.
    results = {r["gold_ref"]: r for r in run["results"]}
    assert results["GAUT"]["ranked_refs"] == results["GHYG"]["ranked_refs"] == ["GAUT"]
    assert run["metrics"]["all"]["found"] == 0.5
    assert results["GAUT"]["verdicts"] == {
        "correct": True,
        "memory_correct": False,
        "faithful": True,
    }
    assert "Selon le guide" not in json.dumps(run)
    answers = _saved_answers(tmp_path)
    assert (answers["model"], answers["judge"], answers["dataset"]) == ("agent", "judge", "anssi")
    assert [answer["answer"] for answer in answers["results"]] == ["Selon le guide"] * 2
    assert answers["results"][0]["memory_answer"] == "De mémoire"
    assert "correct" in out.getvalue() and "judge is the agent" not in out.getvalue()
    assert settings.RAG_SEARCH_METHOD is None


@respx.mock
def test_a_question_answered_without_searching_is_a_miss(models, monkeypatch):
    """No forced search: the agent is called once, and the question counts as a miss."""
    search = _mock_search()
    calls = []

    async def agent_model(_messages, info):
        calls.append(bool(info.function_tools))
        yield "Sans chercher"

    _use_agent(monkeypatch, models, agent_model)

    call_command("rag_eval_run", "--questions", "1", "--save", stdout=StringIO())

    # The agent with tools once, then from memory.
    assert calls == [True, False]
    assert not search.calls
    run = load_run("latest", "anssi")
    (result,) = run["results"]
    assert (result["agent_searched"], result["ranked_refs"]) == (False, [])
    assert run["metrics"]["all"]["found"] == 0.0
    assert "faithful" not in result["verdicts"]


@respx.mock
@pytest.mark.parametrize("arguments", ["{}", '{"query": null}'])
def test_a_call_with_invalid_arguments_is_not_a_search(models, monkeypatch, arguments):
    """A call the tool rejected, which the agent then gave up, does not fail the question."""
    search = _mock_search()

    async def agent_model(messages, info):
        if info.function_tools and isinstance(messages[-1].parts[-1], UserPromptPart):
            yield {0: DeltaToolCall("document_search_rag", arguments)}
        else:
            yield "Sans chercher"

    _use_agent(monkeypatch, models, agent_model)

    call_command("rag_eval_run", "--questions", "1", "--save", stdout=StringIO())

    assert not search.calls
    (result,) = load_run("latest", "anssi")["results"]
    assert (result["agent_searched"], result["ranked_refs"]) == (False, [])


@respx.mock
def test_every_search_of_the_agent_counts(models, monkeypatch):
    """Ranks are the first search's, which returned fewer than 4 chunks: the gold guide only
    in the second search is found, but not in the first search's chunks."""
    respx.post(SEARCH_URL).mock(
        side_effect=[
            _results(*[_chunk("GHOM")] * 2),
            _results(_chunk("GAUT"), _chunk("GHYG")),
        ]
    )

    async def agent_model(messages, info):
        searches = sum(
            isinstance(part, ToolCallPart) for message in messages for part in message.parts
        )
        if info.function_tools and searches < 2:
            arguments = json.dumps({"query": f"recherche {searches}"})
            yield {0: DeltaToolCall("document_search_rag", arguments)}
        else:
            yield "Selon le guide"

    _use_agent(monkeypatch, models, agent_model)

    call_command("rag_eval_run", "--questions", "1", "--save", stdout=StringIO())

    run = load_run("latest", "anssi")
    (result,) = run["results"]
    assert result["ranked_refs"] == ["GHOM"] * 2 + ["GAUT", "GHYG"]
    metrics = run["metrics"]["all"]
    assert (metrics["found"], metrics["hit@4"], metrics["mrr"]) == (1.0, 0.0, 0.0)


@respx.mock
def test_our_questions_judge_refusals_and_follow_ups(models, tmp_path, monkeypatch):
    """Our questions are asked with ANSSI's. One the guides don't cover is judged on saying
    so, with no answer from memory.
    A follow-up comes after the previous question, and is judged on its target's answer and
    faithful to the chunks or the previous answer. A question that fails is reported, the
    others' answers are still saved, but not the run, which would not compare with the
    baseline, and the command fails. Judging with the agent's model is warned about."""
    _mock_search()
    anssi.EXTRA_QUESTIONS.write_text(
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

    monkeypatch.setattr(rag_eval_run, "judge_model_hrid", lambda: "agent")
    with pytest.raises(CommandError, match="1 question failed, the run is not saved"):
        call_command("rag_eval_run", "--save", stdout=out)

    assert not (tmp_path / "runs").exists()

    assert "judge is the agent" in out.getvalue()
    results = _saved_answers(tmp_path)["results"]
    saved = {result["question_id"]: result for result in results}
    assert set(saved) == {"GAUT.Q.1", "GAUT.Q.2", "GHYG.Q.1", "N1", "F1"}
    assert "Failed N2: ModelHTTPError" in out.getvalue()
    assert (saved["N1"]["type"], saved["N1"]["memory_answer"]) == ("no_answer", None)
    assert (saved["F1"]["type"], saved["F1"]["memory_answer"]) == ("follow_up", "De mémoire")
    assert [search["query"] for search in saved["F1"]["searches"]] == [
        "Qu'est-ce qu'un facteur ? / Et lui ?"
    ]
    # N1: correct, faithful; F1: correct, from memory, faithful.
    prompts = models["prompts"]
    assert (sum("Hors sujet" in p for p in prompts), sum("Et lui" in p for p in prompts)) == (2, 3)
    assert any(agent_run.NO_ANSWER_RUBRIC in prompt for prompt in prompts)
    (faithful,) = [p for p in prompts if agent_run.FAITHFUL_RUBRIC in p and "Et lui" in p]
    assert "Un facteur est un élément." in faithful


def _millions(amount):
    return f"{amount / 1_000_000:.2f} M€".replace(".", ",")


@respx.mock
def test_communes_answers_are_scored_without_a_judge(models, tmp_path, monkeypatch):
    """Every file is listed; a question naming a file is searched in that file only. Each
    question is scored on its type's checks, with no judge and no answer from memory."""
    corpus = communes.documents()
    ids = {document.name: str(100 + index) for index, document in enumerate(corpus)}
    by_id = {rag_id: document for document, rag_id in zip(corpus, ids.values(), strict=True)}
    monkeypatch.setattr(rag_eval_run, "load_state", _state(ids))

    def search(request):
        """Albert returns the text of the document the search is restricted to, if any."""
        document_ids = json.loads(request.content).get("document_ids") or []
        return _results(
            *(_chunk(by_id[str(rag_id)].name, by_id[str(rag_id)].text) for rag_id in document_ids)
        )

    respx.post(SEARCH_URL).mock(side_effect=search)

    async def agent_model(messages, _info):
        question = messages[0].parts[-1].content
        named = [d for d in corpus if d.name in question or d.commune in question]
        if isinstance(messages[-1].parts[-1], UserPromptPart):
            listed = _listed_documents(messages)
            assert len(listed) == len(corpus)
            arguments = {"query": question}
            scoped = [doc["document_id"] for doc in listed if doc["title"] in question]
            if scoped:
                arguments["document_id"] = scoped[0]
            yield {0: DeltaToolCall("document_search_rag", json.dumps(arguments))}
        else:
            yield " ; ".join(f"{d.commune} : {_millions(d.amount)}" for d in named)

    _use_agent(monkeypatch, models, agent_model)
    out = StringIO()

    call_command("rag_eval_run", "--dataset", "communes", "--questions", "6", stdout=out)

    assert models["prompts"] == []
    answers = _saved_answers(tmp_path)
    assert answers["dataset"] == "communes"
    results = {result["question_id"]: result for result in answers["results"]}
    assert {r["type"] for r in results.values()} == set(communes.SCORES)
    for result in results.values():
        assert tuple(result["verdicts"]) == communes.SCORES[result["type"]]
    scoped = results["scoped-03"]
    assert scoped["verdicts"] == {"right_document": True, "correct": True, "no_foreign": True}
    (scoped_search,) = scoped["searches"]
    assert scoped_search["document_id"] is not None
    assert scoped["gold_ref"] == ""
    # Unscoped searches return nothing here, and the agent answers each budget rounded.
    assert results["list-24"]["verdicts"] == {"all_found": False, "all_attributed": True}
    assert results["derived-05"]["verdicts"] == {"result": False, "ingredients": True}
    assert "right_document" in out.getvalue()


@respx.mock
def test_service_public_is_scored_on_retrieval_only(models, monkeypatch):
    """Pages are listed by id, not by their title, which is the question: no judge call and
    no answer from memory."""
    question = Question("F1", "Comment faire ?", "F1", "Particulier", "", "")
    monkeypatch.setattr(service_public, "load_questions", lambda: [question])
    monkeypatch.setattr(rag_eval_run, "load_state", _state({"F1": "80", "F2": "81"}))
    respx.post(SEARCH_URL).mock(return_value=_results(_chunk("F1")))
    calls = []

    async def agent_model(messages, info):
        calls.append(bool(info.function_tools))
        if isinstance(messages[-1].parts[-1], UserPromptPart):
            titles = [document["title"] for document in _listed_documents(messages)]
            assert sorted(titles) == ["F1.html", "F2.html"]
            yield {0: DeltaToolCall("document_search_rag", json.dumps({"query": "faire"}))}
        else:
            yield "Selon la page"

    _use_agent(monkeypatch, models, agent_model)

    call_command("rag_eval_run", "--dataset", "service-public", "--save", stdout=StringIO())

    assert calls == [True, True]
    assert models["prompts"] == []
    (result,) = load_run("latest", "service-public")["results"]
    assert (result["ranked_refs"], result["verdicts"]) == (["F1"], {})


@respx.mock
@pytest.mark.usefixtures("models")
def test_a_lost_index_names_the_command_that_rebuilds_it(monkeypatch):
    """Albert's 404 on the search, or a missing index state, fails the run with the command
    to index the dataset."""
    respx.post(SEARCH_URL).mock(return_value=Response(404, json={"detail": "not found"}))

    with pytest.raises(CommandError, match="rag-eval-index"):
        call_command("rag_eval_run", "--questions", "1", stdout=StringIO())

    def missing(index_name):
        raise FileNotFoundError(index_name)

    monkeypatch.setattr(rag_eval_run, "load_state", missing)
    with pytest.raises(CommandError, match='RAG_EVAL_ARGS="--dataset service-public"'):
        call_command("rag_eval_run", "--dataset", "service-public", stdout=StringIO())


@pytest.mark.usefixtures("models")
def test_a_cancelled_question_is_a_failure(monkeypatch):
    """A cancelled question is reported, so the incomplete run is not saved."""
    questions = [Question(qid, "?", qid, "Particulier", "", "") for qid in ("F1", "F2")]

    async def run_question(question, *_args):
        if question.id == "F1":
            raise asyncio.CancelledError
        return question.id

    monkeypatch.setattr(agent_run, "_run_question", run_question)
    monkeypatch.setattr(agent_run, "_documents_note", lambda *_args: asyncio.sleep(0, ""))

    runs, failures = asyncio.run(agent_run.run_questions("service-public", questions, "7", []))

    assert runs == ["F2"]
    assert isinstance(failures["F1"], asyncio.CancelledError)
