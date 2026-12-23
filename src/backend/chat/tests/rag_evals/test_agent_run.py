"""Tests for the RAG eval run: the real agent answers, its searches and answers are scored."""

import asyncio
import json
import shutil
from datetime import UTC, datetime
from io import StringIO

from django.core.management import CommandError, call_command

import pytest
import respx
from httpx import ConnectError, HTTPStatusError, Request, Response
from pydantic_ai.exceptions import ModelHTTPError
from pydantic_ai.messages import ModelResponse, ToolCallPart, UserPromptPart, is_retry
from pydantic_ai.models.function import DeltaToolCall, FunctionModel

from chat.agent_rag.document_rag_backends.albert_rag_backend import AlbertRagBackend
from chat.agents import base
from chat.llm_configuration import LLModel, LLMProvider
from chat.rag_evals import agent_run
from chat.rag_evals.dataset import EXAMPLE, Question
from chat.rag_evals.indexing import IndexState, document_digests

COMMAND = "chat.management.commands.rag_eval_run"
SEARCH_URL = "https://albert.api.etalab.gouv.fr/v1/search"
B3 = "casier-judiciaire-bulletin-3.md"
# The example's documents, by Albert document id.
DOCUMENTS = {"photo-identite-guichet.md": "70", "permis-changement-adresse.md": "71", B3: "72"}


def _run(dataset, *args, stdout=None):
    call_command("rag_eval_run", "--dataset", str(dataset), *args, stdout=stdout or StringIO())


def _saved_run(dataset):
    """The only run saved."""
    (path,) = (dataset / "output" / "runs").glob("*.json")
    return json.loads(path.read_text())


def _saved_answers(dataset):
    """The only answers file saved for the agent model."""
    (path,) = (dataset / "output" / "answers" / "agent").glob("*.json")
    return json.loads(path.read_text())


def _write_state(dataset, documents):
    """The index state `make rag-eval-index` would have written, of `documents` as they are."""
    path = dataset / "output" / "state" / "example.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    digests = document_digests(dataset / "documents")
    state = IndexState(
        index_name="example",
        collection_id="7",
        documents=documents,
        digests={name: digests[name] for name in documents},
        parser="chat.agent_rag.document_converter.parser.AlbertParser",
        indexed_at=datetime(2026, 11, 30, tzinfo=UTC),
        albert_models=["bge-m3"],
    )
    path.write_text(state.model_dump_json())


def _write_questions(dataset, *questions):
    (dataset / "questions.jsonl").write_text("\n".join(json.dumps(q) for q in questions))


def _configuration(hrid, tools=()):
    return LLModel(
        hrid=hrid,
        model_name=hrid,
        human_readable_name=hrid,
        provider=LLMProvider(
            hrid="openai", kind="openai", base_url="https://llm.test/v1", api_key="key"
        ),
        is_active=True,
        system_prompt="system prompt",
        tools=list(tools),
    )


def _chunk(document_name, content="Texte de la page"):
    return {
        "method": "semantic",
        "chunk": {"id": 1, "content": content, "metadata": {"document_name": document_name}},
        "score": 0.8,
    }


def _results(*chunks):
    return Response(200, json={"data": list(chunks), "usage": {"prompt_tokens": 1}})


def _mock_search():
    """Albert returns one chunk of the bulletin n°3 page for every search."""
    return respx.post(SEARCH_URL).mock(return_value=_results(_chunk(B3)))


def _listing(messages):
    _, listing = messages[-1].instructions.split("attached to this conversation:\n")
    return json.JSONDecoder().raw_decode(listing)[0]


def _listed_documents(messages):
    return _listing(messages)["documents"]


def _use_agent(monkeypatch, models, agent_model):
    models["agent"] = FunctionModel(stream_function=agent_model)
    monkeypatch.setattr(base, "prepare_custom_model", lambda config: models[config.hrid])


@pytest.fixture(name="dataset")
def dataset_fixture(tmp_path):
    """A copy of the example, indexed and parsed as is, so its outputs go to tmp_path."""
    path = tmp_path / "example"
    shutil.copytree(EXAMPLE, path, ignore=shutil.ignore_patterns("output"))
    _write_state(path, DOCUMENTS)
    parsed = path / "output" / "parsed" / "example"
    parsed.mkdir(parents=True)
    for document in DOCUMENTS:
        shutil.copy(path / "documents" / document, parsed / f"{document}.md")
    return path


@pytest.fixture(name="models")
def models_fixture(settings, monkeypatch):
    """An agent that searches the bulletin n°3 page, and a judge that fails answers from
    memory. Albert's models are known. The agent's configuration has a tool the eval leaves
    out.

    Returns the models by hrid, with the prompts the judge received under "prompts"."""
    settings.LLM_CONFIGURATIONS = {
        "agent": _configuration("agent", ["get_current_weather"]),
        "judge": _configuration("judge"),
    }
    settings.LLM_DEFAULT_MODEL_HRID = "agent"
    settings.LLM_EVAL_JUDGE_MODEL_HRID = "judge"
    monkeypatch.setattr(agent_run, "BACKOFF_SECONDS", 0)
    monkeypatch.setattr(f"{COMMAND}.fetch_model_ids", lambda: ["bge-m3"])
    prompts = []
    # Busy, then unreachable: both retried.
    busy = [ModelHTTPError(503, "agent"), ConnectError("unreachable")]

    async def agent_model(messages, info):
        if busy:
            raise busy.pop()
        assert [tool.name for tool in info.function_tools] in ([], ["document_search_rag"])
        if not info.function_tools:
            yield "De mémoire"
        elif isinstance(messages[-1].parts[-1], UserPromptPart):
            documents = {d["title"]: d["document_id"] for d in _listed_documents(messages)}
            assert sorted(documents) == sorted(DOCUMENTS)
            assert "project_documents" not in _listing(messages)
            query = messages[-1].parts[-1].content
            arguments = json.dumps({"query": query, "document_id": documents[B3]})
            yield "Je cherche."
            yield {1: DeltaToolCall("document_search_rag", arguments)}
        else:
            yield "Selon la page"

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
def test_a_run_scores_the_agents_searches_and_judges_its_answer(models, dataset, settings):
    """The agent searches a listed document with the production payload. Retrieval is scored
    on the chunks it got. Its whole answer, also the text before its search, is judged
    correct, and faithful to the chunks and listed documents; the one from memory correct.
    The run records the settings and no text, which goes to the answers file with the
    chunks."""
    search = _mock_search()
    out = StringIO()

    _run(dataset, "--save", stdout=out)

    payload = json.loads(search.calls[0].request.content)
    assert (payload["collection_ids"], payload["document_ids"]) == ([7], [72])
    assert (payload["limit"], payload["score_threshold"]) == (4, 0.6)
    assert len(search.calls) == 5
    assert len(models["prompts"]) == 15
    run = _saved_run(dataset)
    assert (run["dataset"], run["settings"]["RAG_SEARCH_RESULTS_COUNT"]) == ("example", 4)
    assert run["settings"]["LLM_DEFAULT_MODEL_HRID"] == "agent"
    assert run["as_project"] is False
    # 3 of the 5 questions are about the bulletin n°3 page, which every search returns.
    results = {r["question_id"]: r for r in run["results"]}
    assert results["permis-adresse"]["ranked_refs"] == [B3]
    assert run["metrics"]["all"]["found"] == pytest.approx(3 / 5)
    assert run["metrics"]["Usuelle"]["n"] == 2
    assert results["b3-prix"]["verdicts"] == {
        "correct": True,
        "memory_correct": False,
        "faithful": True,
    }
    assert "Selon la page" not in json.dumps(run)
    answers = _saved_answers(dataset)
    assert (answers["model"], answers["judge"], answers["dataset"]) == ("agent", "judge", "example")
    assert [result["answer"] for result in answers["results"]] == [
        "Je cherche.\n\nSelon la page"
    ] * 5
    assert answers["results"][0]["memory_answer"] == "De mémoire"
    search = answers["results"][0]["searches"][0]
    assert (search["contents"], search["scores"]) == (["Texte de la page"], [0.8])
    faithful = [prompt for prompt in models["prompts"] if "passages" in prompt]
    assert len(faithful) == 5
    assert all("Je cherche." in prompt and B3 in prompt for prompt in faithful)
    assert "correct" in out.getvalue() and "judge is the agent" not in out.getvalue()
    assert [line for line in out.getvalue().splitlines() if line[:4] in ("1/5 ", "5/5 ")]
    assert out.getvalue().count(": ok\n") == 5
    # Every span is in the parsed pages, none in the chunk the searches return: the
    # correct answers did not come from them.
    assert (run["metrics"]["all"]["parsed"], run["metrics"]["all"]["span_recall@4"]) == (
        1.0,
        0.0,
    )
    assert run["metrics"]["all"]["correct_without_span"] == 1.0
    assert "span_recall@4" in out.getvalue()
    assert settings.RAG_SEARCH_METHOD is None


@respx.mock
def test_a_question_without_expected_answer_is_only_judged_faithful(models, dataset):
    """No expected answer: no correctness verdict and no run without documents. A question
    without a document has no rank scores."""
    _mock_search()
    _write_questions(
        dataset,
        {"id": "q1", "question": "Combien coûte le bulletin n°3 ?", "document": B3},
        {"id": "q2", "question": "Et sans document ?"},
    )

    _run(dataset, "--save")

    assert all("De mémoire" not in prompt for prompt in models["prompts"])
    run = _saved_run(dataset)
    results = {r["question_id"]: r for r in run["results"]}
    assert results["q1"]["verdicts"] == results["q2"]["verdicts"] == {"faithful": True}
    assert run["metrics"]["all"]["found"] == 1.0
    assert _saved_answers(dataset)["results"][0]["memory_answer"] is None


@respx.mock
@pytest.mark.usefixtures("models")
def test_the_answer_from_memory_has_its_own_token_count(dataset):
    """The same question with and without an expected answer costs the main answer the
    same tokens: those of the answer from memory are apart."""
    _mock_search()
    question = {"question": "Combien coûte le bulletin n°3 ?", "document": B3}
    _write_questions(
        dataset, {"id": "q1", "expected_answer": "!", **question}, {"id": "q2", **question}
    )
    out = StringIO()

    _run(dataset, "--save", stdout=out)

    judged, unjudged = _saved_answers(dataset)["results"]
    assert judged["input_tokens"] == unjudged["input_tokens"] > 0
    assert judged["memory_input_tokens"] > 0
    assert (unjudged["memory_input_tokens"], unjudged["memory_output_tokens"]) == (0, 0)
    run = _saved_run(dataset)
    assert [r["input_tokens"] for r in run["results"]] == [judged["input_tokens"]] * 2
    assert run["metrics"]["all"]["input_tokens"] == judged["input_tokens"]
    assert f"without documents: {judged['memory_input_tokens']} in" in out.getvalue()


@respx.mock
def test_documents_can_be_attached_to_a_project(models, dataset, monkeypatch):
    """The project has the collection and the documents, the conversation none. They are
    listed with production's note, and the agent can filter its search on one of them."""
    search = _mock_search()
    listings, collections = [], []
    init = AlbertRagBackend.__init__

    def spy(self, collection_id=None, read_only_collection_id=None):
        collections.append((collection_id, read_only_collection_id))
        init(self, collection_id, read_only_collection_id)

    monkeypatch.setattr(AlbertRagBackend, "__init__", spy)

    async def agent_model(messages, info):
        if info.function_tools and isinstance(messages[-1].parts[-1], UserPromptPart):
            listings.append(_listing(messages))
            documents = {d["title"]: d["document_id"] for d in listings[0]["project_documents"]}
            arguments = json.dumps({"query": "prix", "document_id": documents[B3]})
            yield {0: DeltaToolCall("document_search_rag", arguments)}
        else:
            yield "Selon la page"

    _use_agent(monkeypatch, models, agent_model)

    out = StringIO()
    _run(dataset, "--as-project", "--questions", "1", "--save", stdout=out)

    assert len(listings) == 1
    listing = listings[0]
    assert listing["documents"] == []
    assert sorted(d["title"] for d in listing["project_documents"]) == sorted(DOCUMENTS)
    assert "come from the user's project library" in listing["note"]
    assert collections == [(None, ["7"])]
    payload = json.loads(search.calls[0].request.content)
    assert (payload["collection_ids"], payload["document_ids"]) == ([7], [72])
    assert _saved_run(dataset)["as_project"] is _saved_answers(dataset)["as_project"] is True
    assert "documents: project" in out.getvalue()


@respx.mock
def test_a_question_answered_without_searching_is_not_a_retrieval_miss(
    models, dataset, monkeypatch
):
    """No forced search: the agent is called once, and the question counts in `no_search`,
    not in the retrieval scores, which the search settings did not affect."""
    search = _mock_search()
    calls = []

    async def agent_model(_messages, info):
        calls.append(bool(info.function_tools))
        yield "Sans chercher"

    _use_agent(monkeypatch, models, agent_model)
    _write_questions(dataset, {"id": "q1", "question": "?", "document": B3, "expected_answer": "!"})

    _run(dataset, "--save")

    # The agent with tools once, then from memory.
    assert calls == [True, False]
    assert not search.calls
    run = _saved_run(dataset)
    (result,) = run["results"]
    assert (result["agent_searched"], result["ranked_refs"]) == (False, [])
    assert run["metrics"]["all"]["no_search"] == 1.0
    assert "found" not in run["metrics"]["all"]
    assert "faithful" not in result["verdicts"]


@respx.mock
@pytest.mark.parametrize("arguments", ["{}", '{"query": null}'])
def test_a_call_with_invalid_arguments_is_not_a_search(models, dataset, monkeypatch, arguments):
    """A call the tool rejected, which the agent then gave up, does not fail the question."""
    search = _mock_search()

    async def agent_model(messages, info):
        if info.function_tools and isinstance(messages[-1].parts[-1], UserPromptPart):
            yield {0: DeltaToolCall("document_search_rag", arguments)}
        else:
            yield "Sans chercher"

    _use_agent(monkeypatch, models, agent_model)

    _run(dataset, "--questions", "1", "--save")

    assert not search.calls
    (result,) = _saved_run(dataset)["results"]
    assert (result["agent_searched"], result["ranked_refs"]) == (False, [])


@respx.mock
def test_every_search_of_the_agent_counts(models, dataset, monkeypatch):
    """Ranks are the first search's, which returned fewer than 4 chunks: the gold document
    only in the second search is found, but not in the first search's chunks."""
    other = "photo-identite-guichet.md"
    respx.post(SEARCH_URL).mock(
        side_effect=[_results(*[_chunk(other)] * 2), _results(_chunk(B3), _chunk(other))]
    )

    async def agent_model(messages, info):
        searches = sum(
            isinstance(part, ToolCallPart) for message in messages for part in message.parts
        )
        if info.function_tools and searches < 2:
            arguments = json.dumps({"query": f"recherche {searches}"})
            yield {0: DeltaToolCall("document_search_rag", arguments)}
        else:
            yield "Selon la page"

    _use_agent(monkeypatch, models, agent_model)
    _write_questions(dataset, {"id": "q1", "question": "?", "document": B3})

    _run(dataset, "--save")

    run = _saved_run(dataset)
    (result,) = run["results"]
    assert result["ranked_refs"] == [other] * 2 + [B3, other]
    metrics = run["metrics"]["all"]
    assert (metrics["found"], metrics["hit@4"], metrics["mrr"]) == (1.0, 0.0, 0.0)


@respx.mock
def test_a_failed_question_fails_the_run_without_saving_it(models, dataset, monkeypatch):
    """A question that fails is reported and the others' answers are still saved, but not
    the run, which lacks it, and the command fails. Judging with the agent's model is
    warned about."""

    async def agent_model(messages, _info):
        if messages[0].parts[-1].content.startswith("Combien coûte"):
            raise ModelHTTPError(500, "agent")
        yield "Sans chercher"

    _use_agent(monkeypatch, models, agent_model)
    monkeypatch.setattr(f"{COMMAND}.judge_model_hrid", lambda: "agent")
    out = StringIO()

    with pytest.raises(CommandError, match="1 question failed, the run is not saved"):
        _run(dataset, "--save", stdout=out)

    assert not (dataset / "output" / "runs").exists()
    assert "Failed b3-prix: ModelHTTPError" in out.getvalue()
    assert " b3-prix: failed\n" in out.getvalue()
    assert "judge is the agent" in out.getvalue()
    saved = [result["question_id"] for result in _saved_answers(dataset)["results"]]
    assert sorted(saved) == ["b3-courrier", "b3-validite", "permis-adresse", "photo-guyane"]


@pytest.mark.usefixtures("models")
def test_a_stale_or_lost_index_or_albert_down_fails_before_any_question_runs(dataset, monkeypatch):
    """A document added or edited after indexing, a missing parse cache or index state,
    fails the run with how to index the dataset, before any paid call: a lost parse cache
    under another index name, as the existing state refuses it. So does Albert failing
    to list its models, which would otherwise lose the paid answers."""

    async def run_questions(*_args):
        raise AssertionError("the questions ran")

    monkeypatch.setattr(f"{COMMAND}.run_questions", run_questions)
    _write_state(dataset, {name: id_ for name, id_ in DOCUMENTS.items() if name != B3})

    with pytest.raises(CommandError, match=f"{B3}.*rag-eval-index"):
        _run(dataset)

    _write_state(dataset, DOCUMENTS)
    with (dataset / "documents" / B3).open("a") as document:
        document.write("Modifié.")
    with pytest.raises(CommandError, match=f"Changed since indexing: {B3}"):
        _run(dataset)

    _write_state(dataset, DOCUMENTS)

    def fetch_model_ids():
        raise ConnectError("Albert is down")

    monkeypatch.setattr(f"{COMMAND}.fetch_model_ids", fetch_model_ids)
    with pytest.raises(ConnectError):
        _run(dataset)

    shutil.rmtree(dataset / "output" / "parsed")
    with pytest.raises(CommandError, match="parsed.*another --index-name"):
        _run(dataset)

    (dataset / "output" / "state" / "example.json").unlink()
    with pytest.raises(CommandError, match="rag-eval-index"):
        _run(dataset)


@respx.mock
@pytest.mark.usefixtures("models")
def test_albert_losing_the_collection_names_the_command_that_rebuilds_it(dataset):
    """Albert's 404 on the search fails the run with the command to index the dataset. The
    answers of the questions that ran before are kept."""
    respx.post(SEARCH_URL).mock(
        side_effect=[_results(_chunk(B3)), Response(404, json={"detail": "not found"})]
    )

    with pytest.raises(CommandError, match="rag-eval-index"):
        _run(dataset, "--questions", "2")

    assert len(_saved_answers(dataset)["results"]) == 1


@respx.mock
def test_a_scoped_search_without_results_counts_and_is_retried(models, dataset, monkeypatch):
    """Production asks the agent to search again without the document filter. The scoped
    search returned no chunk, so the ranks miss, but the second search finds the document."""
    respx.post(SEARCH_URL).mock(side_effect=[_results(), _results(_chunk(B3))])

    async def agent_model(messages, info):
        last = messages[-1].parts[-1]
        if not info.function_tools:
            yield "De mémoire"
        elif isinstance(last, UserPromptPart):
            documents = {d["title"]: d["document_id"] for d in _listed_documents(messages)}
            arguments = json.dumps({"query": "prix", "document_id": documents[B3]})
            yield {0: DeltaToolCall("document_search_rag", arguments)}
        elif is_retry(last):
            yield {0: DeltaToolCall("document_search_rag", json.dumps({"query": "prix"}))}
        else:
            yield "Selon la page"

    _use_agent(monkeypatch, models, agent_model)
    _write_questions(dataset, {"id": "q1", "question": "?", "document": B3})

    _run(dataset, "--save")

    (result,) = _saved_run(dataset)["results"]
    assert (result["ranked_refs"], result["first_search"]) == ([B3], 0)
    searches = _saved_answers(dataset)["results"][0]["searches"]
    assert [search["refs"] for search in searches] == [[], [B3]]


@pytest.mark.usefixtures("dataset")
def test_another_404_fails_the_question_not_the_index(models, dataset, monkeypatch):
    """Only the search's 404 means the collection is gone."""

    async def agent_model(_messages, _info):
        request = Request("POST", "https://llm.test/v1/chat/completions")
        raise HTTPStatusError("not found", request=request, response=Response(404, request=request))
        yield ""  # pylint: disable=unreachable

    _use_agent(monkeypatch, models, agent_model)
    out = StringIO()

    with pytest.raises(CommandError, match="Every question failed"):
        _run(dataset, "--questions", "1", stdout=out)

    assert "HTTPStatusError" in out.getvalue()


@respx.mock
@pytest.mark.usefixtures("models")
def test_unknown_question_fields_are_warned_about_once(dataset):
    """A dataset written for a newer eval still runs."""
    _mock_search()
    _write_questions(
        dataset,
        {"id": "q1", "question": "?", "document": B3, "hint": "x"},
        {"id": "q2", "question": "?", "document": B3, "hint": "y"},
    )
    out = StringIO()

    _run(dataset, stdout=out)

    assert out.getvalue().count("Unknown question fields, ignored: hint") == 1


@pytest.mark.usefixtures("models")
def test_a_cancelled_question_is_a_failure(monkeypatch):
    """A cancelled question is reported, so the incomplete run is not saved."""
    questions = [Question(qid, "?", B3) for qid in ("q1", "q2")]

    async def run_question(question, *_args):
        if question.id == "q1":
            raise asyncio.CancelledError
        return question.id

    monkeypatch.setattr(agent_run, "_run_question", run_question)
    monkeypatch.setattr(agent_run, "_documents_note", lambda *_args: asyncio.sleep(0, ""))

    runs, failures = asyncio.run(agent_run.run_questions(questions, "7", []))

    assert runs == ["q2"]
    assert isinstance(failures["q1"], asyncio.CancelledError)
