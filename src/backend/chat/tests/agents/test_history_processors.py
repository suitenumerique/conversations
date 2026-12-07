"""Tests for history processors."""

import logging
from types import SimpleNamespace

import pytest
from pydantic_ai import (
    Agent,
    ModelMessage,
    ModelRequest,
    ModelResponse,
    TextPart,
    UserPromptPart,
)
from pydantic_ai.capabilities import ProcessHistory
from pydantic_ai.exceptions import ModelHTTPError
from pydantic_ai.messages import (
    ToolCallPart,
    ToolReturnPart,
)
from pydantic_ai.models.function import AgentInfo, FunctionModel

from chat.agents import history_processors
from chat.tokens import (
    compute_conversation_budget,
    compute_document_budget,
    count_approx_tokens,
)


@pytest.fixture
def _received_messages_fixture() -> list[ModelMessage]:
    """Fixture to capture messages received by the function model."""
    return []


@pytest.fixture(name="received_messages")
def received_messages_fixture_alias(
    _received_messages_fixture: list[ModelMessage],
) -> list[ModelMessage]:
    """Expose received messages fixture with a stable pytest name."""
    return _received_messages_fixture


@pytest.fixture(name="function_model")
def function_model_fixture(received_messages: list[ModelMessage]) -> FunctionModel:
    """Fixture to capture model function."""

    def capture_model_function(messages: list[ModelMessage], _info: AgentInfo) -> ModelResponse:
        # Capture exactly what reaches the provider after history processors.
        received_messages.clear()
        received_messages.extend(messages)
        return ModelResponse(parts=[TextPart(content="Provider response")])

    return FunctionModel(capture_model_function)


def _build_turns(turn_count: int) -> list:
    """Build a list of turns for testing."""
    messages = []
    for turn in range(1, turn_count + 1):
        messages.append(ModelRequest(parts=[UserPromptPart(content=[f"user-{turn}"])]))
        messages.append(ModelResponse(parts=[TextPart(content=f"assistant-{turn}")]))
    return messages


def _build_tool_turn(turn: int) -> list:
    """Build one tool-using turn: user, tool call, tool return, answer."""
    call_id = f"call-{turn}"
    return [
        ModelRequest(parts=[UserPromptPart(content=[f"user-{turn}"])]),
        ModelResponse(parts=[ToolCallPart(tool_call_id=call_id, tool_name="search", args="{}")]),
        ModelRequest(
            parts=[
                ToolReturnPart(
                    tool_call_id=call_id,
                    tool_name="search",
                    content=f"result-{turn}",
                )
            ]
        ),
        ModelResponse(parts=[TextPart(content=f"assistant-{turn}")]),
    ]


def _orphan_tool_return_ids(messages: list[ModelMessage]) -> set[str]:
    """Return tool_call_ids answered in `messages` without their call present."""
    call_ids = {
        part.tool_call_id
        for message in messages
        if isinstance(message, ModelResponse)
        for part in message.parts
        if isinstance(part, ToolCallPart)
    }
    return_ids = {
        part.tool_call_id
        for message in messages
        if isinstance(message, ModelRequest)
        for part in message.parts
        if isinstance(part, ToolReturnPart)
    }
    return return_ids - call_ids


def test_history_processors_are_applied_before_provider_call(
    function_model: FunctionModel, received_messages: list[ModelMessage]
):
    """History processors should run before provider invocation."""

    def keep_only_requests(messages: list[ModelMessage]) -> list[ModelMessage]:
        return [msg for msg in messages if isinstance(msg, ModelRequest)]

    agent = Agent(function_model, capabilities=[ProcessHistory(keep_only_requests)])
    message_history = [
        ModelRequest(parts=[UserPromptPart(content="Question 1")]),
        ModelResponse(parts=[TextPart(content="Answer 1")]),
    ]

    agent.run_sync("Question 2", message_history=message_history)
    assert len(received_messages) == 1
    assert isinstance(received_messages[0], ModelRequest)
    user_prompt_contents = [
        part.content for part in received_messages[0].parts if isinstance(part, UserPromptPart)
    ]
    assert user_prompt_contents == ["Question 1", "Question 2"]


def test_build_active_history_keeps_full_history_within_context_window():
    """The whole history is kept when it fits inside the context window."""
    messages = _build_turns(2)

    result = history_processors.build_active_history(
        messages, summary_checkpoint=0, context_messages=10
    )

    assert result == messages


def test_clean_tool_history_redacts_old_tool_returns_but_keeps_latest_tool_result():
    """A previous turn's tool result is compacted, the current turn's stays intact."""
    messages = [
        ModelRequest(parts=[UserPromptPart(content=["user-1"])]),
        ModelResponse(
            parts=[
                ToolCallPart(tool_call_id="old", tool_name="search", args="{}"),
                ToolCallPart(tool_call_id="old-retry", tool_name="search", args="{}"),
            ]
        ),
        ModelRequest(
            parts=[
                ToolReturnPart(
                    tool_call_id="old",
                    tool_name="search",
                    content="large old result",
                ),
                ToolReturnPart(
                    tool_call_id="old-retry",
                    tool_name="search",
                    content="bad arguments, retry",
                    outcome="retried",
                ),
            ]
        ),
        ModelResponse(parts=[TextPart(content="assistant-1")]),
        ModelRequest(parts=[UserPromptPart(content=["user-2"])]),
        ModelResponse(parts=[ToolCallPart(tool_call_id="latest", tool_name="search", args="{}")]),
        ModelRequest(
            parts=[
                ToolReturnPart(
                    tool_call_id="latest",
                    tool_name="search",
                    content="fresh result",
                )
            ]
        ),
    ]

    result = history_processors.clean_tool_history(messages)

    old_return = result[2].parts[0]
    latest_return = result[6].parts[0]
    assert isinstance(old_return, ToolReturnPart)
    assert isinstance(latest_return, ToolReturnPart)
    assert old_return.content == "<search response compacted>"
    assert latest_return.content == "fresh result"
    # A compacted retry must not read as a success to the model.
    assert result[2].parts[1].outcome == "retried"


def test_clean_tool_history_keeps_sequential_tool_cycles_of_the_current_turn():
    """Multi-step tool use inside one turn keeps every result the model asked for."""
    messages = [
        ModelRequest(parts=[UserPromptPart(content=["user-1"])]),
        ModelResponse(parts=[ToolCallPart(tool_call_id="web", tool_name="web_search", args="{}")]),
        ModelRequest(
            parts=[
                ToolReturnPart(
                    tool_call_id="web",
                    tool_name="web_search",
                    content="web result",
                )
            ]
        ),
        ModelResponse(parts=[ToolCallPart(tool_call_id="rag", tool_name="rag_search", args="{}")]),
        ModelRequest(
            parts=[
                ToolReturnPart(
                    tool_call_id="rag",
                    tool_name="rag_search",
                    content="rag result",
                )
            ]
        ),
    ]

    result = history_processors.clean_tool_history(messages)

    # The web search precedes the RAG call but belongs to the same turn, so the
    # model still sees it when it writes the answer.
    assert result[2].parts[0].content == "web result"
    assert result[4].parts[0].content == "rag result"


def test_clean_tool_history_keeps_everything_without_a_user_prompt():
    """With no user prompt to anchor the turn, nothing is compacted."""
    messages = [
        ModelResponse(parts=[ToolCallPart(tool_call_id="only", tool_name="search", args="{}")]),
        ModelRequest(
            parts=[
                ToolReturnPart(
                    tool_call_id="only",
                    tool_name="search",
                    content="result",
                )
            ]
        ),
    ]

    result = history_processors.clean_tool_history(messages)

    assert result[1].parts[0].content == "result"


@pytest.mark.asyncio
async def test_generate_history_summary_returns_summary_and_advances_checkpoint(monkeypatch):
    """Generation summarizes everything after the checkpoint and advances it to the end."""
    summarized_messages = []

    async def fake_summary(messages, *, max_tokens=300, previous_summary=None):
        summarized_messages.extend(messages)
        _ = max_tokens
        _ = previous_summary
        return "summary-v1"

    monkeypatch.setattr(history_processors, "summarize_conversation", fake_summary)
    messages = _build_turns(3)

    summary, checkpoint = await history_processors.generate_history_summary(messages)

    assert summary == "summary-v1"
    assert checkpoint == len(messages)
    assert summarized_messages == messages


@pytest.mark.asyncio
async def test_generate_history_summary_summarizes_only_after_checkpoint(monkeypatch):
    """With an existing checkpoint, only messages after it are sent to the model."""
    summarized_messages = []

    async def fake_summary(messages, *, max_tokens=300, previous_summary=None):
        summarized_messages.extend(messages)
        _ = max_tokens
        _ = previous_summary
        return "summary-v2"

    monkeypatch.setattr(history_processors, "summarize_conversation", fake_summary)
    messages = _build_turns(5)

    summary, checkpoint = await history_processors.generate_history_summary(
        messages, summary_checkpoint=6
    )

    assert summary == "summary-v2"
    assert checkpoint == len(messages)
    assert summarized_messages == messages[6:]


@pytest.mark.asyncio
async def test_summarize_conversation_propagates_provider_errors(monkeypatch):
    """Provider API errors propagate so the Celery task can retry the transient case.

    Swallowing them (returning None) would turn every transient blip into a
    non-retryable SummarizationRequiredError — the regression this guards against.
    """

    class _FailingAgent:
        async def run(self, *_args, **_kwargs):
            """Simulate a transient provider failure."""
            raise ModelHTTPError(status_code=503, model_name="summ")

    monkeypatch.setattr(history_processors, "SummarizationAgent", _FailingAgent)

    messages = _build_turns(1)
    with pytest.raises(ModelHTTPError):
        await history_processors.summarize_conversation(messages, max_tokens=100)


@pytest.mark.asyncio
async def test_generate_history_summary_raises_when_output_empty(monkeypatch):
    """Genuinely empty model output raises SummarizationRequiredError (non-retryable)."""

    class _EmptyAgent:
        async def run(self, *_args, **_kwargs):
            """Simulate the model returning empty output."""
            return SimpleNamespace(output="")

    monkeypatch.setattr(history_processors, "SummarizationAgent", _EmptyAgent)

    messages = _build_turns(2)
    with pytest.raises(history_processors.SummarizationRequiredError):
        await history_processors.generate_history_summary(messages)


def test_build_active_history_starts_at_checkpoint_minus_context():
    """The window starts `context_messages` before the checkpoint, aligned to a user turn."""
    messages = _build_turns(5)

    result = history_processors.build_active_history(
        messages, summary_checkpoint=6, context_messages=1
    )

    # Raw start is index 5 (an assistant response); alignment walks it back to
    # the user message that opens that turn.
    assert result == messages[4:]


def test_build_active_history_drops_the_summarized_prefix():
    """A large already-summarized prefix is dropped from the runtime window."""
    messages = [
        ModelRequest(parts=[UserPromptPart(content=["old user " + ("x " * 500)])]),
        ModelResponse(parts=[TextPart(content="old assistant " + ("x " * 500))]),
        ModelRequest(parts=[UserPromptPart(content=["context user"])]),
        ModelResponse(parts=[TextPart(content="context assistant")]),
        ModelRequest(parts=[UserPromptPart(content=["new user"])]),
        ModelResponse(parts=[TextPart(content="new assistant")]),
    ]

    result = history_processors.build_active_history(
        messages, summary_checkpoint=4, context_messages=1
    )

    # Alignment pulls the start back to "context user"; the large prefix
    # (indices 0-1) is still dropped.
    assert result == messages[2:]


def test_build_active_history_never_empty_when_checkpoint_at_end():
    """pydantic-ai rejects empty processed history, so the last message is kept."""
    messages = _build_turns(2)

    result = history_processors.build_active_history(
        messages, summary_checkpoint=len(messages), context_messages=1
    )

    assert result == messages[2:]


def test_build_active_history_never_opens_the_window_on_an_orphan_tool_return():
    """A window edge landing inside a tool cycle is aligned back to the user turn."""
    messages = _build_turns(2) + _build_tool_turn(3)

    # Raw start would be index 6, the ModelRequest carrying the tool return
    # whose ToolCallPart sits at index 5.
    result = history_processors.build_active_history(
        messages, summary_checkpoint=len(messages), context_messages=2
    )

    assert result == messages[4:]
    assert isinstance(result[0], ModelRequest)
    assert any(isinstance(part, UserPromptPart) for part in result[0].parts)
    assert not _orphan_tool_return_ids(result)


def test_build_active_history_alignment_survives_tool_history_compaction():
    """Compacted stale returns are still ToolReturnParts, so alignment must hold."""
    messages = _build_turns(1) + _build_tool_turn(2) + _build_tool_turn(3)
    cleaned = history_processors.clean_tool_history(messages)

    # The older cycle is compacted but stays a ToolReturnPart, so it still
    # needs its ToolCallPart in the window.
    compacted_return = cleaned[4].parts[0]
    assert isinstance(compacted_return, ToolReturnPart)
    assert compacted_return.content == "<search response compacted>"

    # Raw start would be index 4, the compacted return whose call sits at index 3.
    result = history_processors.build_active_history(
        cleaned, summary_checkpoint=len(cleaned), context_messages=6
    )

    assert result == cleaned[2:]
    assert not _orphan_tool_return_ids(result)


def test_build_active_history_falls_back_when_no_user_turn_precedes():
    """A degenerate history with no user prompt keeps the unaligned window start."""
    messages = [
        ModelResponse(parts=[TextPart(content="assistant-1")]),
        ModelResponse(parts=[TextPart(content="assistant-2")]),
    ]

    result = history_processors.build_active_history(
        messages, summary_checkpoint=len(messages), context_messages=1
    )

    assert result == messages[1:]


def test_build_active_history_budget_leaves_a_fitting_window_untouched():
    """A window already within budget is the same one the message count picks."""
    messages = _build_turns(5)

    assert history_processors.build_active_history(
        messages, summary_checkpoint=6, context_messages=1, message_token_budget=10_000
    ) == history_processors.build_active_history(messages, summary_checkpoint=6, context_messages=1)


def test_build_active_history_evicts_an_oversized_retained_entry():
    """One entry above budget must not pin the retained tail in the window."""
    messages = [
        ModelRequest(parts=[UserPromptPart(content=["paste " + ("x " * 4000)])]),
        ModelResponse(parts=[TextPart(content="ok")]),
        ModelRequest(parts=[UserPromptPart(content=["recent user"])]),
        ModelResponse(parts=[TextPart(content="recent assistant")]),
    ]

    unbounded = history_processors.build_active_history(
        messages, summary_checkpoint=2, context_messages=10
    )
    bounded = history_processors.build_active_history(
        messages, summary_checkpoint=2, context_messages=10, message_token_budget=200
    )

    # The message count alone keeps the summarized paste; the budget evicts it.
    assert unbounded == messages
    assert bounded == messages[2:]


def test_build_active_history_keeps_unsummarized_messages_over_budget():
    """Everything after the checkpoint is absent from the summary, so it stays."""
    messages = [
        ModelRequest(parts=[UserPromptPart(content=["small"])]),
        ModelResponse(parts=[TextPart(content="ok")]),
        ModelRequest(parts=[UserPromptPart(content=["paste " + ("x " * 4000)])]),
        ModelResponse(parts=[TextPart(content="answer")]),
    ]

    result = history_processors.build_active_history(
        messages, summary_checkpoint=2, context_messages=10, message_token_budget=200
    )

    assert result == messages[2:]


def test_build_active_history_budget_shrink_keeps_tool_cycles_intact():
    """Shrinking to budget steps forward whole turns, never mid tool-cycle."""
    messages = _build_tool_turn(1) + _build_tool_turn(2)

    result = history_processors.build_active_history(
        messages, summary_checkpoint=len(messages), context_messages=10, message_token_budget=1
    )

    assert _orphan_tool_return_ids(result) == set()


def test_summarization_stops_re_triggering_after_an_oversized_message():
    """A landed summary must clear the condition, not re-arm it every turn.

    Replays the reported case: a pasted text far above budget, then ordinary
    questions. The window used to keep the paste until it aged past
    `context_messages`, so the trigger stayed true and every turn paid for a
    blocking summarization that could not change the outcome.
    """
    budget = 200
    messages = [
        ModelRequest(parts=[UserPromptPart(content=["paste " + ("x " * 4000)])]),
        ModelResponse(parts=[TextPart(content="ok")]),
    ]
    checkpoint = 0
    fired = []

    for turn in range(6):
        fires = history_processors.should_generate_conversation_summary(
            messages,
            summary_checkpoint=checkpoint,
            message_token_budget=budget,
            context_messages=10,
        )
        fired.append(fires)
        if fires:
            # What the Celery task does: fold everything in, advance the checkpoint.
            checkpoint = len(messages)
        messages = messages + [
            ModelRequest(parts=[UserPromptPart(content=[f"question-{turn}"])]),
            ModelResponse(parts=[TextPart(content=f"answer-{turn}")]),
        ]

    assert fired == [True, False, False, False, False, False]


def test_clean_tool_history_has_no_summary_checkpoint_behavior():
    """The pydantic-ai history processor path only cleans tools."""
    messages = _build_turns(2)

    result = history_processors.clean_tool_history(messages)

    assert result == messages


@pytest.mark.asyncio
async def test_generate_history_summary_raises_when_model_returns_nothing(monkeypatch):
    """No degraded turn: an empty summary raises so the task retries."""

    async def fake_summary(_messages, *, max_tokens=300, previous_summary=None):
        _ = max_tokens, previous_summary

    monkeypatch.setattr(history_processors, "summarize_conversation", fake_summary)
    messages = _build_turns(20)

    with pytest.raises(history_processors.SummarizationRequiredError):
        await history_processors.generate_history_summary(messages)


def test_should_generate_conversation_summary_when_budget_exceeded():
    """Frontend summary event should trigger only when over budget."""
    messages = _build_turns(3)
    assert history_processors.should_generate_conversation_summary(messages, message_token_budget=1)
    assert not history_processors.should_generate_conversation_summary(
        messages, message_token_budget=10_000
    )
    assert not history_processors.should_generate_conversation_summary(
        messages,
        summary_checkpoint=len(messages),
        message_token_budget=1,
        context_messages=1,
    )
    assert not history_processors.should_generate_conversation_summary(
        messages,
        summary_checkpoint=28,
        message_token_budget=1,
        context_messages=1,
    )
    messages_with_large_summarized_prefix = [
        ModelRequest(parts=[UserPromptPart(content=["old user " + ("x " * 500)])]),
        ModelResponse(parts=[TextPart(content="old assistant " + ("x " * 500))]),
        ModelRequest(parts=[UserPromptPart(content=["context user"])]),
        ModelResponse(parts=[TextPart(content="context assistant")]),
        ModelRequest(parts=[UserPromptPart(content=["new user"])]),
        ModelResponse(parts=[TextPart(content="new assistant")]),
    ]
    assert not history_processors.should_generate_conversation_summary(
        messages_with_large_summarized_prefix,
        summary_checkpoint=4,
        message_token_budget=100,
        context_messages=1,
    )


def test_resolve_conversation_budget_no_max_context_uses_default(settings):
    """Models without max_token_context fall back to DEFAULT_MAX_TOKEN_CONTEXT."""
    settings.DEFAULT_MAX_TOKEN_CONTEXT = 8192
    settings.DOCUMENT_CONTEXT_SECURITY_BUFFER_TOKENS = 1000
    settings.DOCUMENT_CONTEXT_BUDGET_RATIO = 0.5

    class Cfg:  # pylint: disable=missing-class-docstring
        max_token_context = None

    # int(8192*0.5)-1000=3096
    assert history_processors.resolve_conversation_budget(Cfg()) == 3096


def test_resolve_conversation_budget_zero_max_context(settings):
    """max_token_context=0 returns 0 (trimming disabled)."""
    settings.DOCUMENT_CONTEXT_SECURITY_BUFFER_TOKENS = 1000
    settings.DOCUMENT_CONTEXT_BUDGET_RATIO = 0.5

    class Cfg:  # pylint: disable=missing-class-docstring
        max_token_context = 0

    assert history_processors.resolve_conversation_budget(Cfg()) == 0


def test_resolve_conversation_budget_formula(settings):
    """Budget is computed as int(max*(1-ratio))-buffer."""
    settings.DOCUMENT_CONTEXT_SECURITY_BUFFER_TOKENS = 1000
    settings.DOCUMENT_CONTEXT_BUDGET_RATIO = 0.5

    class Cfg:  # pylint: disable=missing-class-docstring
        max_token_context = 10_000

    # int(10000*0.5)-1000=4000
    assert history_processors.resolve_conversation_budget(Cfg()) == 4000


def test_resolve_conversation_budget_zero_ratio(settings):
    """budget_ratio=0 allocates the full context window to conversation."""
    settings.DOCUMENT_CONTEXT_SECURITY_BUFFER_TOKENS = 0
    settings.DOCUMENT_CONTEXT_BUDGET_RATIO = 0.0

    class Cfg:  # pylint: disable=missing-class-docstring
        max_token_context = 10_000

    assert history_processors.resolve_conversation_budget(Cfg()) == 10_000


@pytest.mark.parametrize("budget_ratio", [0.0, 0.3, 0.5, 0.7, 1.0])
@pytest.mark.parametrize("security_buffer", [0, 1000])
@pytest.mark.parametrize("max_token_context", [4000, 10_000, 128_000])
def test_document_and_conversation_budgets_never_jointly_exceed_context(
    max_token_context, budget_ratio, security_buffer
):
    """Documents and history partition the window; together they never overflow it.

    The two budgets split `max_token_context` by `budget_ratio` / `(1 - ratio)`,
    each minus the security buffer, so summarization bounding the history share
    is enough to keep the whole request within the model's context window.
    """
    document_budget = compute_document_budget(max_token_context, budget_ratio, security_buffer)
    conversation_budget = compute_conversation_budget(
        max_token_context, budget_ratio, security_buffer
    )

    assert document_budget + conversation_budget <= max_token_context


def test_budget_partition_leaves_only_the_security_buffer_as_slack():
    """At a large-doc ratio the buffer is the sole headroom between the two budgets."""
    max_token_context = 10_000
    budget_ratio = 0.7
    security_buffer = 1000

    document_budget = compute_document_budget(max_token_context, budget_ratio, security_buffer)
    conversation_budget = compute_conversation_budget(
        max_token_context, budget_ratio, security_buffer
    )

    # 7000-1000=6000 docs + 3000-1000=2000 history = 8000; the missing 2000 is
    # exactly the two security buffers. A ratio/buffer change that breaks the
    # partition would push this sum past max_token_context and fail loudly.
    assert document_budget == 6000
    assert conversation_budget == 2000
    assert max_token_context - (document_budget + conversation_budget) == 2 * security_buffer


def test_resolve_conversation_budget_logs_warning_when_buffer_exceeds_context(settings, caplog):
    """A warning is logged when the security buffer leaves no tokens for conversation."""
    settings.DOCUMENT_CONTEXT_SECURITY_BUFFER_TOKENS = 10_000
    settings.DOCUMENT_CONTEXT_BUDGET_RATIO = 0.5

    class Cfg:  # pylint: disable=missing-class-docstring
        max_token_context = 5_000

    with caplog.at_level(logging.WARNING, logger="chat.agents.history_processors"):
        result = history_processors.resolve_conversation_budget(Cfg())

    assert result == 0
    assert [r.msg["event"] for r in caplog.records if r.name == history_processors.__name__] == [
        "history_summary_disabled_zero_budget"
    ]


def test_resolve_conversation_budget_deducts_system_prompt(settings):
    """System prompt tokens are subtracted from the conversation budget."""
    settings.DOCUMENT_CONTEXT_SECURITY_BUFFER_TOKENS = 0
    settings.DOCUMENT_CONTEXT_BUDGET_RATIO = 0.0
    system_prompt = "You are a helpful assistant."

    class CfgNoPrompt:  # pylint: disable=missing-class-docstring
        max_token_context = 10_000
        system_prompt = None

    class CfgWithPrompt:  # pylint: disable=missing-class-docstring
        max_token_context = 10_000
        system_prompt = "You are a helpful assistant."

    budget_without = history_processors.resolve_conversation_budget(CfgNoPrompt())
    budget_with = history_processors.resolve_conversation_budget(CfgWithPrompt())
    assert budget_with == budget_without - count_approx_tokens(system_prompt)


def test_safe_clean_tool_history_falls_back_to_raw_history(monkeypatch):
    """Unexpected cleanup errors should not break the conversation flow."""
    messages = _build_turns(2)

    def raise_cleanup(_messages):
        raise RuntimeError("cleanup failed")

    monkeypatch.setattr(history_processors, "clean_tool_history", raise_cleanup)

    result = history_processors.safe_clean_tool_history(messages)

    assert result == messages
