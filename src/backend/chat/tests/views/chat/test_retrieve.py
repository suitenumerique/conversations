"""Unit tests for retrieving chat conversations in the chat API view."""

import pytest
from rest_framework import status

from core.factories import UserFactory

from chat.ai_sdk_types import FileUIPart, TextUIPart, UIMessage
from chat.factories import ChatConversationFactory, ChatProjectFactory
from chat.llm_configuration import LLModel, LLMProvider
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


def test_retrieve_conversation(api_client):
    """Test retrieving a single chat conversation as the owner."""
    chat_conversation = ChatConversationFactory()

    url = f"/api/v1.0/chats/{chat_conversation.pk}/"
    api_client.force_login(chat_conversation.owner)
    response = api_client.get(url)

    assert response.status_code == status.HTTP_200_OK
    assert response.data["id"] == str(chat_conversation.pk)
    assert response.data["title"] == chat_conversation.title


def test_retrieve_conversation_nests_project(api_client):
    """Retrieve nests the project as {id, title, icon} (not a bare id) so the
    client can read the conversation's project without a second request."""
    project = ChatProjectFactory()
    chat_conversation = ChatConversationFactory(project=project, owner=project.owner)

    url = f"/api/v1.0/chats/{chat_conversation.pk}/"
    api_client.force_login(project.owner)
    response = api_client.get(url)

    assert response.status_code == status.HTTP_200_OK
    assert response.data["project"] == {
        "id": str(project.pk),
        "title": project.title,
        "icon": project.icon,
    }


def test_retrieve_conversation_without_project(api_client):
    """Retrieve returns project=None for a conversation with no project."""
    chat_conversation = ChatConversationFactory(project=None)

    url = f"/api/v1.0/chats/{chat_conversation.pk}/"
    api_client.force_login(chat_conversation.owner)
    response = api_client.get(url)

    assert response.status_code == status.HTTP_200_OK
    assert response.data["project"] is None


def test_retrieve_other_user_conversation_fails(api_client):
    """Test that retrieving another user's conversation returns a 404 error."""
    chat_conversation = ChatConversationFactory()

    other_user = UserFactory()
    url = f"/api/v1.0/chats/{chat_conversation.pk}/"
    api_client.force_login(other_user)
    response = api_client.get(url)

    assert response.status_code == status.HTTP_404_NOT_FOUND


def test_retrieve_conversation_anonymous(api_client):
    """Test retrieving a conversation as an anonymous user returns a 401 error."""
    chat_conversation = ChatConversationFactory()

    url = f"/api/v1.0/chats/{chat_conversation.pk}/"
    response = api_client.get(url)

    assert response.status_code == status.HTTP_401_UNAUTHORIZED


@pytest.mark.parametrize("pagination_enabled", [True, False])
def test_retrieve_without_limit_returns_everything(api_client, settings, pagination_enabled):
    """A client that does not ask for a page keeps getting the whole history."""
    settings.CONVERSATION_PAGINATION_ENABLED = pagination_enabled
    chat_conversation = ChatConversationFactory(messages=_turns(25))

    api_client.force_login(chat_conversation.owner)
    response = api_client.get(f"/api/v1.0/chats/{chat_conversation.pk}/")

    assert response.status_code == status.HTTP_200_OK
    assert len(response.data["messages"]) == 50
    assert response.data["has_more"] is False


def test_retrieve_with_limit(api_client, settings):
    """`limit` keeps the latest turns and says that older ones exist."""
    settings.CONVERSATION_PAGINATION_ENABLED = True
    chat_conversation = ChatConversationFactory(messages=_turns(25))

    api_client.force_login(chat_conversation.owner)
    response = api_client.get(f"/api/v1.0/chats/{chat_conversation.pk}/?limit=20")

    assert response.status_code == status.HTTP_200_OK
    assert len(response.data["messages"]) == 40
    assert response.data["messages"][0]["id"] == "u6"
    assert response.data["messages"][-1]["id"] == "a25"
    assert response.data["has_more"] is True


def test_retrieve_ignores_limit_when_pagination_disabled(api_client, settings):
    """With the setting off, a client asking for a page gets the whole history."""
    settings.CONVERSATION_PAGINATION_ENABLED = False
    chat_conversation = ChatConversationFactory(messages=_turns(25))

    api_client.force_login(chat_conversation.owner)
    response = api_client.get(f"/api/v1.0/chats/{chat_conversation.pk}/?limit=20")

    assert response.status_code == status.HTTP_200_OK
    assert len(response.data["messages"]) == 50
    assert response.data["has_more"] is False


def test_retrieve_with_limit_keeps_pending_turn(api_client, settings):
    """The turn that has not landed comes on top of the page."""
    settings.CONVERSATION_PAGINATION_ENABLED = True
    chat_conversation = ChatConversationFactory(messages=_turns(3))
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
    response = api_client.get(f"/api/v1.0/chats/{chat_conversation.pk}/?limit=2")

    assert response.status_code == status.HTTP_200_OK
    messages = response.data["messages"]
    assert [message["id"] for message in messages[:4]] == ["u2", "a2", "u3", "a3"]
    assert [message["role"] for message in messages[4:]] == ["user", "assistant"]
    assert messages[-1]["id"] == "pending-answer"
    assert messages[-1]["metadata"]["interrupted"] is True
    assert response.data["has_more"] is True


def test_retrieve_with_limit_still_reports_old_images(api_client, settings):
    """`images_skipped` covers the whole history, not only the returned page."""
    settings.CONVERSATION_PAGINATION_ENABLED = True
    settings.LLM_CONFIGURATIONS = {
        "text-only-model": LLModel(
            hrid="text-only-model",
            model_name="text-only-llm",
            human_readable_name="Text only",
            is_active=True,
            supports_image=False,
            system_prompt="ok",
            tools=[],
            provider=LLMProvider(hrid="provider", base_url="https://x", api_key="k"),
        ),
    }
    messages = _turns(2)
    messages[0].parts.append(
        FileUIPart(
            type="file",
            filename="sample.png",
            mediaType="image/png",
            url="/media-key/x/sample.png",
        )
    )
    chat_conversation = ChatConversationFactory(messages=messages, model_hrid="text-only-model")

    api_client.force_login(chat_conversation.owner)
    response = api_client.get(f"/api/v1.0/chats/{chat_conversation.pk}/?limit=1")

    assert response.status_code == status.HTTP_200_OK
    assert [message["id"] for message in response.data["messages"]] == ["u2", "a2"]
    assert response.data["images_skipped"] is True


@pytest.mark.parametrize("pagination_enabled", [True, False])
@pytest.mark.parametrize("limit", ["0", "101", "abc"])
def test_retrieve_invalid_limit(api_client, settings, limit, pagination_enabled):
    """A limit out of bounds is refused, whether or not pagination is on."""
    settings.CONVERSATION_PAGINATION_ENABLED = pagination_enabled
    chat_conversation = ChatConversationFactory()

    api_client.force_login(chat_conversation.owner)
    response = api_client.get(f"/api/v1.0/chats/{chat_conversation.pk}/?limit={limit}")

    assert response.status_code == status.HTTP_400_BAD_REQUEST
    assert "limit" in str(response.data)
