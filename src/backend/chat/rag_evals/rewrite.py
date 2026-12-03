"""Turn each question into the query the production agent sends to its document search.

The conversation agent is built with the production `document_search_rag` tool and
RAG instructions, and the `query` of its first call to that tool is kept, without
running the tool. When the agent answers without searching, that is recorded and
the call is made again with the search forced, so every question gets a query.
Queries are cached per dataset and model, because an LLM does not rewrite a
question the same way twice, and drawn again when a prompt changes.
"""

import asyncio
import dataclasses
import hashlib
import json
from collections.abc import Awaitable, Callable

from pydantic_ai import Agent
from pydantic_ai.capabilities import AbstractCapability
from pydantic_ai.exceptions import ModelHTTPError
from pydantic_ai.messages import ToolCallPart
from pydantic_ai.settings import ModelSettings

from chat.agents.conversation import PREVENT_URL_HALLUCINATION_INSTRUCTION, ConversationAgent
from chat.clients.pydantic_ai import ATTACHED_DOCUMENTS_NOTE
from chat.rag_evals.base import DATA_DIR, Question
from chat.rag_evals.search import AgentQuery
from chat.tools.descriptions import (
    DOCUMENT_SEARCH_RAG_SYSTEM_PROMPT,
    DOCUMENT_SEARCH_RAG_TOOL_DESCRIPTION,
    DOCUMENT_SUMMARIZE_SYSTEM_PROMPT,
)
from chat.tools.document_search_rag import add_document_rag_search_tool

TOOL_NAME = "document_search_rag"
CONCURRENCY = 4
RETRIED_STATUSES = (429, 503)
ATTEMPTS = 5
BACKOFF_SECONDS = 5


@dataclasses.dataclass
class _ForceSearch(AbstractCapability):
    """Make the model call the search tool instead of answering.

    Set per step, as pydantic-ai refuses a static forced tool; the eval stops at the
    first step anyway.
    """

    def get_model_settings(self):
        return lambda _ctx: ModelSettings(tool_choice=[TOOL_NAME])


def build_agent(
    model_hrid: str,
    force_search: bool = False,
    documents_note: str = ATTACHED_DOCUMENTS_NOTE,
) -> ConversationAgent:
    """The conversation agent with the instructions and search tool production adds for RAG."""
    agent = ConversationAgent(
        model_hrid=model_hrid, language="fr", capabilities=[_ForceSearch()] if force_search else []
    )
    add_document_rag_search_tool(agent)
    agent.instructions(lambda: DOCUMENT_SUMMARIZE_SYSTEM_PROMPT)
    agent.instructions(lambda: documents_note)
    return agent


def _prompts_sha256(agent: ConversationAgent) -> str:
    """Fingerprint of the model and the prompts behind a query, except the date, new every day."""
    prompts = (
        agent.configuration.model_name,
        agent.get_system_prompt(),
        PREVENT_URL_HALLUCINATION_INSTRUCTION,
        DOCUMENT_SEARCH_RAG_SYSTEM_PROMPT,
        DOCUMENT_SEARCH_RAG_TOOL_DESCRIPTION,
        DOCUMENT_SUMMARIZE_SYSTEM_PROMPT,
        ATTACHED_DOCUMENTS_NOTE,
    )
    return hashlib.sha256(json.dumps(prompts).encode()).hexdigest()


async def _first_query(agent: Agent, text: str) -> str | None:
    """The query of the agent's first document search, or None when it answers without one."""
    async with agent.iter(text) as run:
        async for node in run:
            if Agent.is_call_tools_node(node):
                return next(
                    (
                        part.args_as_dict()["query"]
                        for part in node.model_response.parts
                        if isinstance(part, ToolCallPart) and part.tool_name == TOOL_NAME
                    ),
                    None,
                )
    return None


async def with_retries[T](call: Callable[[], Awaitable[T]]) -> T:
    """The result of `call`, retried with backoff while the LLM is rate limited or busy."""
    for attempt in range(ATTEMPTS - 1):
        try:
            return await call()
        except ModelHTTPError as error:
            if error.status_code not in RETRIED_STATUSES:
                raise
            await asyncio.sleep(2**attempt * BACKOFF_SECONDS)
    return await call()


async def _rewrite_into(
    agent: ConversationAgent, forced_agent: Agent, questions: list[Question], cache: dict
) -> None:
    semaphore = asyncio.Semaphore(CONCURRENCY)
    prompts_sha256 = _prompts_sha256(agent)

    async def rewrite(question: Question) -> None:
        async with semaphore:
            query = await with_retries(lambda: _first_query(agent, question.text))
            searched = query is not None
            if not searched:
                query = await with_retries(lambda: _first_query(forced_agent, question.text))
            if query is None:
                raise RuntimeError(f"The model ignored the forced search on {question.id}")
        cache[question.id] = {
            "question": question.text,
            "query": query,
            "searched": searched,
            "prompts_sha256": prompts_sha256,
        }

    await asyncio.gather(*(rewrite(question) for question in questions))


def rewrite_queries(
    questions: list[Question], dataset: str, model_hrid: str
) -> dict[str, AgentQuery]:
    """The agent's query for each question id, from the cache or the LLM."""
    path = DATA_DIR / "rewrites" / dataset / f"{model_hrid}.json"
    cache = json.loads(path.read_text()) if path.exists() else {}
    agent = build_agent(model_hrid)
    current = _prompts_sha256(agent)
    missing = [
        q
        for q in questions
        if (entry := cache.get(q.id, {})).get("question") != q.text
        or entry.get("prompts_sha256") != current
    ]
    if missing:
        try:
            forced_agent = build_agent(model_hrid, force_search=True)
            asyncio.run(_rewrite_into(agent, forced_agent, missing, cache))
        finally:
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(json.dumps(cache, indent=2, ensure_ascii=False))
    return {
        question.id: AgentQuery(cache[question.id]["query"], cache[question.id]["searched"])
        for question in questions
    }
