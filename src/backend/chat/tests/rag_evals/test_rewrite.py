"""Tests for rewriting questions into the agent's search queries."""

import json
from contextlib import ExitStack

from pydantic_ai.exceptions import ModelHTTPError
from pydantic_ai.messages import ModelResponse, TextPart, ToolCallPart
from pydantic_ai.models.function import FunctionModel

from chat.clients.pydantic_ai import ATTACHED_DOCUMENTS_NOTE
from chat.llm_configuration import LLModel, LLMProvider
from chat.rag_evals import rewrite
from chat.rag_evals.base import Question
from chat.rag_evals.search import AgentQuery


def _question(question_id, text):
    return Question(question_id, text, "GAUT", "Usuelle", "", "")


def test_rewrite_keeps_the_agent_search_query_and_caches_it(settings, tmp_path, monkeypatch):
    """The production agent's first document_search_rag query is kept without running the
    tool, after retrying a busy LLM; when it answers directly, the search is forced and
    marked as not searched. Cached queries are reused until the question or a
    prompt changes."""
    settings.LLM_CONFIGURATIONS = {
        "eval-model": LLModel(
            hrid="eval-model",
            model_name="eval",
            human_readable_name="Eval model",
            provider=LLMProvider(
                hrid="openai", kind="openai", base_url="https://llm.test/v1", api_key="key"
            ),
            is_active=True,
            system_prompt="system prompt",
            tools=[],
        )
    }
    monkeypatch.setattr(rewrite, "DATA_DIR", tmp_path)
    monkeypatch.setattr(rewrite, "BACKOFF_SECONDS", 0)
    prompts = []

    def model(messages, info):
        prompts.append(messages[0].parts[-1].content)
        assert [tool.name for tool in info.function_tools] == ["document_search_rag"]
        assert ATTACHED_DOCUMENTS_NOTE in messages[0].instructions
        if prompts.count("Bonjour") == 1 and prompts[-1] == "Bonjour":
            raise ModelHTTPError(503, "eval", {"detail": "Model is too busy"})
        forced = (info.model_settings or {}).get("tool_choice") == ["document_search_rag"]
        if "facteur" in prompts[-1] or forced:
            query = "facteur" if "facteur" in prompts[-1] else "salutation"
            return ModelResponse(parts=[ToolCallPart("document_search_rag", {"query": query})])
        return ModelResponse(parts=[TextPart("Bonjour !")])

    real_build_agent = rewrite.build_agent
    with ExitStack() as stack:

        def build_agent(model_hrid, force_search=False):
            agent = real_build_agent(model_hrid, force_search)
            stack.enter_context(agent.override(model=FunctionModel(model)))
            return agent

        monkeypatch.setattr(rewrite, "build_agent", build_agent)
        questions = [_question("Q1", "Qu'est-ce qu'un facteur ?"), _question("Q2", "Bonjour")]

        first = rewrite.rewrite_queries(questions, "anssi", "eval-model")
        cached = rewrite.rewrite_queries(questions, "anssi", "eval-model")
        changed = rewrite.rewrite_queries([_question("Q2", "Salut")], "anssi", "eval-model")
        monkeypatch.setattr(rewrite, "DOCUMENT_SUMMARIZE_SYSTEM_PROMPT", "New prompt")
        rewrite.rewrite_queries([_question("Q2", "Salut")], "anssi", "eval-model")

    assert (
        first
        == cached
        == {
            "Q1": AgentQuery("facteur", searched=True),
            "Q2": AgentQuery("salutation", searched=False),
        }
    )
    assert changed == {"Q2": AgentQuery("salutation", searched=False)}
    # Bonjour: busy, answered, forced; Salut: answered, forced, for each prompt.
    assert sorted(prompts) == ["Bonjour"] * 3 + ["Qu'est-ce qu'un facteur ?"] + ["Salut"] * 4
    saved = json.loads((tmp_path / "rewrites" / "anssi" / "eval-model.json").read_text())
    assert saved["Q1"].pop("prompts_sha256") != saved["Q2"]["prompts_sha256"]
    assert saved["Q1"] == {
        "question": "Qu'est-ce qu'un facteur ?",
        "query": "facteur",
        "searched": True,
    }
