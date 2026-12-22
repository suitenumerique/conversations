"""Unit tests for reading the older messages of a conversation in the chat API view."""

import pytest
from rest_framework import status

from core.factories import UserFactory

from chat.ai_sdk_types import TextUIPart, UIMessage
from chat.factories import ChatConversationFactory
from chat.models import ChatStreamChunk

pytestmark = pytest.mark.django_db


def _turns(count):
    """Build `count` turns, with ids u1 a1 u2 a2..."""
    return [
        UIMessage(
            id=f"{role[0]}{number}",
            role=role,
            parts=[TextUIPart(type="text", text=f"{role} {number}")],
        )
        for number in range(1, count + 1)
        for role in ("user", "assistant")
    ]


def test_messages_walks_back_through_the_history(api_client, settings):
    """Following the cursor returns every message once, 20 turns at a time."""
    settings.CONVERSATION_PAGINATION_ENABLED = True
    chat_conversation = ChatConversationFactory(messages=_turns(45))
    url = f"/api/v1.0/chats/{chat_conversation.pk}/"
    api_client.force_login(chat_conversation.owner)

    page = api_client.get(url, {"limit": 20}).data
    pages = [page["messages"]]
    while page["has_more"]:
        response = api_client.get(f"{url}messages/", {"before": pages[0][0]["id"]})
        assert response.status_code == status.HTTP_200_OK
        page = response.data
        pages.insert(0, page["messages"])

    assert [len(messages) for messages in pages] == [10, 40, 40]
    assert [message["id"] for messages in pages for message in messages] == [
        message.id for message in chat_conversation.messages
    ]


def test_messages_limit(api_client):
    """`limit` sets the number of turns, and works with the setting off: a tab
    opened while pagination was on can still read its older messages."""
    chat_conversation = ChatConversationFactory(messages=_turns(3))

    api_client.force_login(chat_conversation.owner)
    response = api_client.get(
        f"/api/v1.0/chats/{chat_conversation.pk}/messages/", {"before": "u3", "limit": 1}
    )

    assert response.status_code == status.HTTP_200_OK
    assert [message["id"] for message in response.data["messages"]] == ["u2", "a2"]
    assert response.data["messages"][0]["parts"][0]["text"] == "user 2"
    assert response.data["has_more"] is True


def test_messages_ignores_list_parameters(api_client):
    """The title search of the list has no effect here."""
    chat_conversation = ChatConversationFactory(messages=_turns(2))

    api_client.force_login(chat_conversation.owner)
    response = api_client.get(
        f"/api/v1.0/chats/{chat_conversation.pk}/messages/",
        {"before": "u2", "title": "other"},
    )

    assert response.status_code == status.HTTP_200_OK
    assert [message["id"] for message in response.data["messages"]] == ["u1", "a1"]


def test_messages_leaves_out_the_pending_turn(api_client):
    """The turn that has not landed belongs to the latest page only."""
    chat_conversation = ChatConversationFactory(messages=_turns(2))
    ChatStreamChunk.objects.create(
        conversation=chat_conversation,
        message_id="pending-answer",
        seq=0,
        parts=[
            {"kind": "request", "parts": [{"part_kind": "user-prompt", "content": "And then?"}]},
            {"kind": "response", "parts": [{"part_kind": "text", "content": "Then"}]},
        ],
    )

    api_client.force_login(chat_conversation.owner)
    response = api_client.get(f"/api/v1.0/chats/{chat_conversation.pk}/messages/", {"before": "u2"})

    assert response.status_code == status.HTTP_200_OK
    assert [message["id"] for message in response.data["messages"]] == ["u1", "a1"]
    assert response.data["has_more"] is False


@pytest.mark.parametrize(
    "params, field",
    [
        ({}, "before"),
        ({"before": "nope"}, "before"),
        ({"before": "u2", "limit": 0}, "limit"),
        ({"before": "u2", "limit": 101}, "limit"),
    ],
)
def test_messages_invalid_params(api_client, params, field):
    """A missing or unknown cursor and a limit out of bounds are refused."""
    chat_conversation = ChatConversationFactory(messages=_turns(2))

    api_client.force_login(chat_conversation.owner)
    response = api_client.get(f"/api/v1.0/chats/{chat_conversation.pk}/messages/", params)

    assert response.status_code == status.HTTP_400_BAD_REQUEST
    assert field in str(response.data)


def test_messages_other_user_conversation_fails(api_client):
    """Another user's conversation is not found."""
    chat_conversation = ChatConversationFactory(messages=_turns(2))

    api_client.force_login(UserFactory())
    response = api_client.get(f"/api/v1.0/chats/{chat_conversation.pk}/messages/", {"before": "u2"})

    assert response.status_code == status.HTTP_404_NOT_FOUND


def test_messages_anonymous(api_client):
    """An anonymous user cannot read messages."""
    chat_conversation = ChatConversationFactory(messages=_turns(2))

    response = api_client.get(f"/api/v1.0/chats/{chat_conversation.pk}/messages/", {"before": "u2"})

    assert response.status_code == status.HTTP_401_UNAUTHORIZED
