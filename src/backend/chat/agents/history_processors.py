"""History processors for model message cleanup."""

import dataclasses

from django.conf import settings

import structlog
from pydantic_ai import ImageUrl
from pydantic_ai.messages import (
    BinaryContent,
    ModelMessage,
    ModelRequest,
    ModelResponse,
    TextPart,
    ToolCallPart,
    ToolReturnPart,
    UserPromptPart,
)

from chat.constants import IMAGE_MIME_PREFIX
from chat.tokens import compute_conversation_budget as _compute_conversation_budget
from chat.tokens import count_approx_tokens
from chat.tools.descriptions import CONVERSATION_SUMMARY_TOOL_DESCRIPTION

from .summarize import SummarizationAgent

logger = structlog.get_logger(__name__)

SUMMARY_SYSTEM_PREFIX = (
    "[Conversation summary from previous turns] (context only, not a user request):\n"
)

_TOKENS_PER_PART_OVERHEAD = 4  # framing/delimiters per message part
_TOKENS_PER_MESSAGE_OVERHEAD = 4  # per-message envelope

# Conservative flat estimate per image part. Precise estimation is model-specific,
# so a constant keeps the estimator model-agnostic while ensuring we never silently
# under-count images.
_IMAGE_TOKEN_ESTIMATE = 1500


class SummarizationRequiredError(Exception):
    """A summary was required to fit the token budget but could not be generated."""


def _stringify_message_content(content: object) -> str:
    """Convert part content to a plain text representation."""
    if content is None:
        return ""
    if isinstance(content, str):
        return content
    if isinstance(content, (list, tuple)):
        return " ".join(_stringify_message_content(c) for c in content)
    if hasattr(content, "content"):
        return _stringify_message_content(content.content)
    if hasattr(content, "text"):
        return _stringify_message_content(content.text)
    return ""


def _format_exchanges_for_summary(messages: list[ModelMessage]) -> str:
    """Render user/assistant turns as `Role: text` lines for the summary prompt.

    Only `UserPromptPart` and assistant `TextPart` content is carried into the
    running summary. `ToolCallPart`/`ToolReturnPart` content is intentionally
    excluded: tool history (web search, RAG lookups) is transient context, not
    durable conversation substance, and is stripped separately by
    `safe_clean_tool_history`. Note the known asymmetry that
    `_estimate_part_tokens` still counts tool-part tokens toward the budget, so
    tool-heavy turns can trigger summarization without contributing summary text.
    """
    lines = []

    for msg in messages:
        if isinstance(msg, ModelRequest):
            role = "User"
            parts = (p for p in msg.parts if isinstance(p, UserPromptPart))
        elif isinstance(msg, ModelResponse):
            role = "Assistant"
            parts = (p for p in msg.parts if isinstance(p, TextPart))
        else:
            continue

        for part in parts:
            content = part.content
            text = _stringify_message_content(content).strip()
            if text:
                lines.append(f"{role}: {text}")
    return "\n".join(lines)


async def summarize_conversation(
    messages: list[ModelMessage], *, max_tokens: int, previous_summary: str | None = None
) -> str | None:
    """Generate an updated running summary, folding `previous_summary` into `messages`.

    Returns the new summary text, or None when the model produces no output.
    Provider API errors are left to propagate so the Celery task can retry
    transient failures (see `RETRYABLE_SUMMARIZATION_ERRORS`).
    """
    summarization_agent = SummarizationAgent()
    latest_summary = previous_summary or ""
    exchanges = _format_exchanges_for_summary(messages)
    prompt = (CONVERSATION_SUMMARY_TOOL_DESCRIPTION + "\n\n").format(
        exchanges=exchanges, latest_summary=latest_summary
    )
    resp = await summarization_agent.run(
        prompt,
        model_settings={"max_tokens": max_tokens},
    )
    updated_summary = (resp.output or "").strip()
    return updated_summary or None


def _find_user_turn_start(messages: list[ModelMessage], start: int) -> int | None:
    """Return the index of the nearest user message at or before `start`, or None."""
    # `start` indexes a real message for any non-empty history; the clamp only
    # keeps the empty-history case out of range.
    for index in range(min(start, len(messages) - 1), -1, -1):
        message = messages[index]
        if isinstance(message, ModelRequest) and any(
            isinstance(part, UserPromptPart) for part in message.parts
        ):
            return index
    return None


def _current_turn_tool_call_ids(messages: list[ModelMessage]) -> set[str]:
    """Return the tool_call_ids issued since the last user prompt.

    A single turn can run several tool cycles in sequence (a web search, then a
    RAG lookup, then the answer). `ProcessHistory` re-runs this cleanup before
    *every* model request inside a run, so keying on the most recent tool-call
    response alone would compact the earlier cycles of the turn in progress and
    strip results the model asked for moments earlier. Everything from the last
    `UserPromptPart` onward belongs to the turn being answered, so it is kept.

    With no user prompt at all (degenerate synthetic history) the whole list is
    treated as the current turn: compaction has no meaningful anchor, and
    keeping context is the safe direction.
    """
    turn_start = _find_user_turn_start(messages, len(messages) - 1)
    return {
        part.tool_call_id
        for message in messages[turn_start or 0 :]
        if isinstance(message, ModelResponse)
        for part in message.parts
        if isinstance(part, ToolCallPart) and isinstance(part.tool_call_id, str)
    }


def _clean_request_parts(parts: list, kept_tool_call_ids: set[str]) -> list:
    """Replace previous turns' tool returns with a compact placeholder."""
    kept_parts = []
    for part in parts:
        if not isinstance(part, ToolReturnPart):
            kept_parts.append(part)
            continue
        if part.tool_call_id in kept_tool_call_ids:
            kept_parts.append(part)
            continue
        tool_name = getattr(part, "tool_name", None) or "unknown_tool"
        kept_parts.append(
            ToolReturnPart(
                tool_call_id=part.tool_call_id,
                tool_name=tool_name,
                content=f"<{tool_name} response compacted>",
                outcome=part.outcome,
            )
        )
    return kept_parts


def clean_tool_history(messages: list[ModelMessage]) -> list[ModelMessage]:
    """Compact previous turns' tool returns while preserving the current turn."""
    kept_tool_call_ids = _current_turn_tool_call_ids(messages)
    cleaned_history: list[ModelMessage] = []

    for message in messages:
        if isinstance(message, ModelRequest):
            kept_parts = _clean_request_parts(message.parts, kept_tool_call_ids)
            if kept_parts:
                cleaned_history.append(dataclasses.replace(message, parts=kept_parts))
            continue

        cleaned_history.append(message)

    return cleaned_history


def safe_clean_tool_history(messages: list[ModelMessage]) -> list[ModelMessage]:
    """Compact tool history, falling back to the input on unexpected errors."""
    try:
        return clean_tool_history(messages)
    except Exception as exc:  # pylint: disable=broad-except
        logger.warning(
            "tool_history_cleanup_failed",
            error_type=type(exc).__name__,
            exc_info=True,
        )
        return messages


def _is_image(item: object) -> bool:
    """Whether a piece of user content is an image the provider counts."""
    if isinstance(item, ImageUrl):
        return True
    return isinstance(item, BinaryContent) and item.is_image


def _image_slots(messages: list[ModelMessage]) -> list[tuple[int, int, int]]:
    """Locate every image in user prompts, in reading order.

    Each slot is (message index, part index, content index).
    """
    return [
        (message_index, part_index, item_index)
        for message_index, message in enumerate(messages)
        if isinstance(message, ModelRequest)
        for part_index, part in enumerate(message.parts)
        if isinstance(part, UserPromptPart) and isinstance(part.content, (list, tuple))
        for item_index, item in enumerate(part.content)
        if _is_image(item)
    ]


def _images_to_keep(
    messages: list[ModelMessage], slots: list[tuple[int, int, int]], max_images: int
) -> set[tuple[int, int, int]]:
    """Pick the images that fit: the current turn's first, then the newest.

    The current turn is the last user prompt. Its own images go first, in the
    order they were attached, so the pinned project images that follow a
    user's attachments are the first of that turn to be left out. Whatever
    room remains goes to earlier turns, newest first.
    """
    turn_start = _find_user_turn_start(messages, len(messages) - 1)
    current = [slot for slot in slots if turn_start is not None and slot[0] >= turn_start]
    earlier = [slot for slot in slots if slot not in current]
    kept = current[:max_images]
    room = max_images - len(kept)
    if room > 0:
        kept += earlier[-room:]
    return set(kept)


def _image_placeholder(item: ImageUrl | BinaryContent, max_images: int) -> str:
    return (
        f"[Image '{item.identifier}' not shown: only the {max_images} most recent "
        "images of the conversation are sent to the model.]"
    )


def cap_images(messages: list[ModelMessage], max_images: int | None) -> list[ModelMessage]:
    """Keep at most `max_images` images in user prompts, for one model request.

    Providers reject a request carrying more images than they allow (Albert
    stops at 8), and every image of the conversation is sent again on each
    turn, so a conversation would otherwise break for good once it holds one
    too many. Dropped images are replaced by a line of text saying so.

    Returns new messages and leaves the given ones alone: they are the run's
    own, which get persisted, and the history must keep every image so a later
    turn can still pick which ones to send. `None` means no known limit.
    """
    if max_images is None:
        return messages
    slots = _image_slots(messages)
    if len(slots) <= max_images:
        return messages

    kept = _images_to_keep(messages, slots, max_images)
    dropped_by_part: dict[tuple[int, int], set[int]] = {}
    for message_index, part_index, item_index in slots:
        if (message_index, part_index, item_index) not in kept:
            dropped_by_part.setdefault((message_index, part_index), set()).add(item_index)

    capped = list(messages)
    for (message_index, part_index), dropped in dropped_by_part.items():
        message = capped[message_index]
        part = message.parts[part_index]
        content = [
            _image_placeholder(item, max_images) if index in dropped else item
            for index, item in enumerate(part.content)
        ]
        parts = list(message.parts)
        parts[part_index] = dataclasses.replace(part, content=content)
        capped[message_index] = dataclasses.replace(message, parts=parts)
    return capped


def _estimate_text_tokens(value: object) -> int:
    """Count tokens for a stringifiable value, ignoring blank content."""
    text = _stringify_message_content(value).strip()
    return count_approx_tokens(text) if text else 0


def _estimate_item_tokens(item: object) -> int:
    """Count tokens for one content item, flat-rating images."""
    if isinstance(item, ImageUrl):
        return _IMAGE_TOKEN_ESTIMATE
    if isinstance(item, BinaryContent) and item.media_type.startswith(IMAGE_MIME_PREFIX):
        return _IMAGE_TOKEN_ESTIMATE
    return _estimate_text_tokens(item)


def _estimate_content_tokens(content: object) -> int:
    """Count tokens for a part's content, whether a scalar or a sequence."""
    if isinstance(content, (list, tuple)):
        return sum(_estimate_item_tokens(item) for item in content)
    return _estimate_text_tokens(content)


def _estimate_args_tokens(args: object) -> int:
    """Count tokens for a tool-call part's args."""
    if isinstance(args, dict):
        return count_approx_tokens(str(args))
    if isinstance(args, str) and args.strip():
        return count_approx_tokens(args)
    return 0


def _estimate_part_tokens(part: object) -> int:
    """Count tokens for one message part: its content plus any tool-call args."""
    return _estimate_content_tokens(getattr(part, "content", "")) + _estimate_args_tokens(
        getattr(part, "args", "")
    )


def _estimate_message_tokens(message: ModelMessage) -> int:
    """Estimate the token weight of one model message."""
    parts = getattr(message, "parts", []) or []
    if not parts:
        return 0

    part_tokens = sum(_estimate_part_tokens(part) for part in parts)
    return part_tokens + (_TOKENS_PER_PART_OVERHEAD * len(parts)) + _TOKENS_PER_MESSAGE_OVERHEAD


def _estimate_history_tokens(messages: list[ModelMessage]) -> int:
    """Estimate token weight for a message list."""
    return sum(_estimate_message_tokens(message) for message in messages)


def _safe_checkpoint(messages: list[ModelMessage], summary_checkpoint: int) -> int:
    """Clamp the stored summary checkpoint to the current history size."""
    return max(0, min(summary_checkpoint, len(messages)))


def _align_to_user_turn(messages: list[ModelMessage], start: int) -> int:
    """Walk `start` back to the nearest user turn so tool cycles stay intact.

    Slicing on a raw index can open the window on a `ModelRequest` holding a
    `ToolReturnPart` whose `ToolCallPart` sits in the dropped prefix. Providers
    reject such an orphaned tool result (the same strictness the Mistral
    tail-patch in `pydantic_ai._run_agent` works around), and compaction does
    not help: `_clean_request_parts` replaces stale returns with a placeholder
    that is still a `ToolReturnPart`.

    Walking backward only ever grows the window, so no context is lost and the
    scan always terminates. Returns `start` unchanged for a degenerate history
    with no user prompt at or before it.
    """
    aligned_start = _find_user_turn_start(messages, start)
    return start if aligned_start is None else aligned_start


def _next_user_turn_start(messages: list[ModelMessage], start: int, limit: int) -> int | None:
    """Return the index of the first user turn strictly after `start`, up to
    `limit` inclusive, or None when the range holds no user message."""
    for index in range(start + 1, min(limit, len(messages) - 1) + 1):
        message = messages[index]
        if isinstance(message, ModelRequest) and any(
            isinstance(part, UserPromptPart) for part in message.parts
        ):
            return index
    return None


def _shrink_to_budget(
    messages: list[ModelMessage], start: int, checkpoint: int, message_token_budget: int
) -> int:
    """Drop whole turns off the front of the retained tail until the window fits.

    `context_messages` caps the retained tail by *message count*, which is a poor
    proxy for its token weight: one oversized entry (a large paste, a fat tool
    result) can hold the window far above budget on its own. Advancing the
    checkpoint cannot evict it, because the window start is derived from the
    checkpoint, so the over-budget condition would survive summarization and
    re-trigger the blocking summary phase every turn.

    Only the pre-checkpoint tail is negotiable: everything from `checkpoint` on
    is not covered by the summary yet and must be kept whatever it costs. Steps
    forward turn by turn so the window still opens on a user prompt and never
    splits a tool cycle.
    """
    while start < checkpoint and _estimate_history_tokens(messages[start:]) > message_token_budget:
        next_start = _next_user_turn_start(messages, start, checkpoint)
        if next_start is None:
            break
        start = next_start
    return start


def build_active_history(
    messages: list[ModelMessage],
    summary_checkpoint: int,
    context_messages: int,
    message_token_budget: int = 0,
) -> list[ModelMessage]:
    """Trim history to the runtime window: the last `context_messages` entries
    before the checkpoint, plus everything after it.

    The window start is aligned back to the nearest user message, so the window
    never opens in the middle of a tool cycle; it therefore holds at least
    `context_messages` entries before the checkpoint, and at most one extra turn
    more.

    With a positive `message_token_budget`, that retained tail is then trimmed
    turn by turn toward the budget (see `_shrink_to_budget`), so an oversized
    entry in the tail cannot pin the window above it. Only messages before
    `checkpoint` are eligible: everything from the checkpoint on has no summary
    covering it yet and is kept whatever it costs, so the returned window can
    still exceed the budget. Passing 0 keeps the message-count window as-is.

    Pure list-slicing, no LLM. This is the history the model actually sees for
    the current turn; the summarized prefix (everything before the window) is
    represented by the persisted summary instead. Never returns empty while
    `messages` is non-empty.
    """
    checkpoint = _safe_checkpoint(messages, summary_checkpoint)
    active_start = _align_to_user_turn(messages, max(0, checkpoint - max(context_messages, 1)))
    if message_token_budget > 0:
        active_start = _shrink_to_budget(messages, active_start, checkpoint, message_token_budget)
    active = messages[active_start:]
    if active:
        return active
    return messages[-1:] if messages else []


def _active_window(
    messages: list[ModelMessage],
    summary_checkpoint: int,
    context_messages: int,
    message_token_budget: int = 0,
) -> tuple[int, list[ModelMessage], int]:
    """Return (clamped checkpoint, active-history slice, its token estimate)."""
    checkpoint = _safe_checkpoint(messages, summary_checkpoint)
    active_history = build_active_history(
        messages, checkpoint, context_messages, message_token_budget
    )
    return checkpoint, active_history, _estimate_history_tokens(active_history)


async def generate_history_summary(
    messages: list[ModelMessage],
    *,
    previous_summary: str | None = None,
    summary_checkpoint: int = 0,
    summary_max_tokens: int = 2048,
) -> tuple[str, int]:
    """Summarize everything after the checkpoint; return (summary, new_checkpoint).

    Called by the Celery task once `should_generate_conversation_summary` has
    confirmed the history is over budget. Summarizes `messages[checkpoint:]`,
    folding in `previous_summary`, and returns the text plus the advanced
    checkpoint (the full message count). Raises `SummarizationRequiredError`
    when the model yields nothing, so the task retries rather than persisting an
    empty summary.
    """
    checkpoint = _safe_checkpoint(messages, summary_checkpoint)
    next_checkpoint = len(messages)
    summary_input = messages[checkpoint:next_checkpoint]
    logger.debug(
        "history_summary_generating",
        checkpoint=checkpoint,
        next_checkpoint=next_checkpoint,
        message_count=len(summary_input),
    )
    summary = await summarize_conversation(
        summary_input,
        max_tokens=summary_max_tokens,
        previous_summary=previous_summary,
    )
    if not summary:
        raise SummarizationRequiredError(
            "Summarization produced no output for the over-budget history "
            f"({len(summary_input)} message(s) after checkpoint {checkpoint})."
        )
    return summary, next_checkpoint


def resolve_conversation_budget(configuration) -> int:
    """Return the token budget for conversation history given an LLM configuration."""
    max_token_context = getattr(configuration, "max_token_context", None)
    if max_token_context is None:
        max_token_context = settings.DEFAULT_MAX_TOKEN_CONTEXT
    security_buffer = settings.DOCUMENT_CONTEXT_SECURITY_BUFFER_TOKENS
    budget_ratio = settings.DOCUMENT_CONTEXT_BUDGET_RATIO
    system_prompt = getattr(configuration, "system_prompt", None)
    system_prompt_tokens = count_approx_tokens(system_prompt) if system_prompt else 0
    conversation_budget = max(
        _compute_conversation_budget(max_token_context, budget_ratio, security_buffer)
        - system_prompt_tokens,
        0,
    )
    if conversation_budget == 0 and max_token_context > 0:
        logger.warning(
            "history_summary_disabled_zero_budget",
            max_token_context=max_token_context,
            security_buffer=security_buffer,
            budget_ratio=budget_ratio,
        )
    return conversation_budget


def should_generate_conversation_summary(
    messages: list[ModelMessage],
    *,
    summary_checkpoint: int = 0,
    message_token_budget: int = 0,
    context_messages: int = 10,
) -> bool:
    """Return True when active history exceeds budget and new messages can be summarized.

    Measures the same window `build_active_history` hands the model, budget
    included, so a summary that lands actually clears the condition instead of
    leaving it true for the next turn to trip over again.
    """
    if message_token_budget <= 0:
        return False

    cleaned_history = safe_clean_tool_history(messages)
    checkpoint, _active, active_tokens = _active_window(
        cleaned_history, summary_checkpoint, context_messages, message_token_budget
    )
    return active_tokens > message_token_budget and len(cleaned_history) > checkpoint
