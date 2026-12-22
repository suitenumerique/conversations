"""Slice a conversation's messages into pages.

A page is made of whole turns, so a question is never split from its answer. A
turn is a user message and everything up to the next user message.
"""

from collections.abc import Sequence

from chat.ai_sdk_types import UIMessage

DEFAULT_TURNS = 20
MAX_TURNS = 100


class UnknownCursorError(ValueError):
    """The cursor is not the id of a message of the conversation."""


def page_of_turns(
    messages: Sequence[UIMessage], limit: int, before: str | None = None
) -> tuple[list[UIMessage], bool]:
    """
    Return the last `limit` turns, oldest message first.

    Args:
        messages: The stored messages of the conversation, oldest first.
        limit: The number of turns to return.
        before: Id of a message: only what precedes it is considered.

    Returns:
        The messages of the page, and whether older ones exist.
    """
    end = len(messages)
    if before is not None:
        end = next((i for i, message in enumerate(messages) if message.id == before), None)
        if end is None:
            raise UnknownCursorError(before)

    questions = [i for i in range(end) if messages[i].role == "user"]
    start = questions[-limit] if len(questions) >= limit else 0
    return list(messages[start:end]), start > 0
