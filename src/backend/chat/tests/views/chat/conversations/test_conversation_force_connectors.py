"""The request's connector forces reach the agent as a list of slugs."""

# pylint: disable=missing-function-docstring

from unittest.mock import patch

import pytest
from rest_framework import status

from chat.clients.pydantic_ai import AIAgentService
from chat.connectors.datagouv import DATAGOUV_SLUG
from chat.factories import ChatConversationFactory

pytestmark = pytest.mark.django_db(transaction=True)


@pytest.mark.parametrize(
    "query, forced",
    [
        (f"?force_connectors={DATAGOUV_SLUG}", [DATAGOUV_SLUG]),
        (f"?force_connectors={DATAGOUV_SLUG}&force_connectors=other", [DATAGOUV_SLUG, "other"]),
        ("", []),
    ],
    ids=["one", "several", "none"],
)
def test_forced_connectors_are_passed_as_slugs(api_client, hello_conversation_data, query, forced):
    """Each `force_connectors` parameter names one slug; the turn drops the ones not allowed."""
    conversation = ChatConversationFactory(owner__language="en-us")
    api_client.force_login(conversation.owner)

    with patch.object(AIAgentService, "stream_data", return_value=iter([])) as stream_data:
        response = api_client.post(
            f"/api/v1.0/chats/{conversation.pk}/conversation/{query}",
            hello_conversation_data,
            format="json",
        )
        assert response.status_code == status.HTTP_200_OK
        _ = b"".join(response.streaming_content)

    assert stream_data.call_args.kwargs["force_connectors"] == forced
