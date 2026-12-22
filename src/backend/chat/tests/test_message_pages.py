"""Unit tests for slicing a conversation's messages into pages of whole turns."""

import pytest

from chat.ai_sdk_types import TextUIPart, UIMessage
from chat.message_pages import UnknownCursorError, page_of_turns


def _messages(ids):
    """Build messages from ids such as "u1 a1": u is the user, a the assistant."""
    return [
        UIMessage(
            id=message_id,
            role="user" if message_id.startswith("u") else "assistant",
            parts=[TextUIPart(type="text", text=message_id)],
        )
        for message_id in ids.split()
    ]


@pytest.mark.parametrize(
    "stored, limit, before, expected, expected_has_more",
    [
        pytest.param("u1 a1 u2 a2 u3 a3", 2, None, "u2 a2 u3 a3", True, id="latest"),
        pytest.param("u1 a1 u2 a2 u3 a3", 2, "u2", "u1 a1", False, id="older"),
        pytest.param("u1 a1 u2 a2 u3 a3", 3, None, "u1 a1 u2 a2 u3 a3", False, id="exact-fit"),
        pytest.param("u1 a1 u2 a2 u3 a3", 2, "u1", "", False, id="before-the-first"),
        pytest.param("", 2, None, "", False, id="empty"),
        pytest.param("u1 u2 a2", 1, None, "u2 a2", True, id="question-without-answer"),
        pytest.param("a0 u1 a1", 1, None, "u1 a1", True, id="leading-answer"),
        pytest.param("a0 u1 a1", 1, "u1", "a0", False, id="leading-answer-page"),
    ],
)
def test_page_of_turns(  # pylint: disable=too-many-arguments
    *, stored, limit, before, expected, expected_has_more
):
    """A page holds the last `limit` whole turns before the cursor."""
    page, has_more = page_of_turns(_messages(stored), limit, before)

    assert [message.id for message in page] == expected.split()
    assert has_more is expected_has_more


def test_page_of_turns_unknown_cursor():
    """An id the conversation does not hold is refused rather than guessed at."""
    with pytest.raises(UnknownCursorError):
        page_of_turns(_messages("u1 a1"), 1, "nope")
