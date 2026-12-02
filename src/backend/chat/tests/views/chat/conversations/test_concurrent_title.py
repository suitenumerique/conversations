"""A user title entered during automatic title generation must win."""

from unittest.mock import patch

from django.utils import timezone

import pytest
from asgiref.sync import sync_to_async

from chat.factories import ChatConversationFactory

pytestmark = pytest.mark.django_db(transaction=True)


@pytest.mark.usefixtures("mock_openai_stream_with_title_generation")
@pytest.mark.parametrize("concurrent_user_edit", [False, True])
def test_user_title_wins(api_client, settings, concurrent_user_edit):
    """A manual rename made during generation stays in the database and stream."""
    settings.AUTO_TITLE_AFTER_USER_MESSAGES = 1
    conversation = ChatConversationFactory(title="Initial")
    api_client.force_login(conversation.owner)
    route = f"/api/v1.0/chats/{conversation.pk}/"
    message = {
        "messages": [
            {
                "id": "test-message",
                "role": "user",
                "content": "Can you explain backpropagation?",
                "parts": [{"text": "Can you explain backpropagation?", "type": "text"}],
                "createdAt": timezone.now().isoformat(),
            }
        ]
    }
    patch_status = []

    async def simulated_title_generation(*args):
        if concurrent_user_edit:
            rename = await sync_to_async(api_client.patch)(
                route, {"title": "Titre choisi"}, format="json"
            )
            patch_status.append(rename.status_code)
            assert rename.status_code == 200 and rename.json()["title"] == "Titre choisi"
        return "Titre automatique"

    with patch("chat.turn.persistence.generate_title", side_effect=simulated_title_generation):
        response = api_client.post(route + "conversation/", message, format="json")
        assert response.status_code == 200 and response.streaming
        stream = b"".join(response.streaming_content).decode("utf-8")

    response = api_client.get(route)
    assert response.status_code == 200
    title = response.json()["title"]
    if concurrent_user_edit:
        assert patch_status == [200]
        assert title == "Titre choisi"
        assert "Titre automatique" not in stream
    else:
        assert title == "Titre automatique"
        assert "Titre automatique" in stream
