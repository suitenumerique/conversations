"""The request's connector force reaches the agent as a list of slugs (#1010)."""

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
    [("?force_datagouv=true", [DATAGOUV_SLUG]), ("", [])],
    ids=["forced", "not forced"],
)
def test_force_datagouv_is_passed_as_the_datagouv_slug(
    api_client, hello_conversation_data, query, forced
):
    """The request still names data.gouv alone; the agent only knows slugs."""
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
