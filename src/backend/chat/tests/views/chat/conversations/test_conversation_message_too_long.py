"""A user message bigger than the model's conversation budget is refused upfront."""

# pylint: disable=missing-function-docstring

import pytest
from rest_framework import status

from chat.factories import ChatConversationFactory
from chat.llm_configuration import LLModel, LLMProvider

pytestmark = pytest.mark.django_db

# Budget = int(2400 * (1 - 0.5)) - 1000 = 200 tokens (no system prompt).
EXPECTED_BUDGET = 200


@pytest.fixture(autouse=True)
def small_context_llm(settings):
    """Pin LLM_CONFIGURATIONS to a single model with a tiny context window."""
    settings.DOCUMENT_CONTEXT_BUDGET_RATIO = 0.5
    settings.DOCUMENT_CONTEXT_SECURITY_BUFFER_TOKENS = 1000
    settings.LLM_DEFAULT_MODEL_HRID = "default-model"
    settings.LLM_CONFIGURATIONS = {
        "default-model": LLModel(
            hrid="default-model",
            model_name="small-llm",
            human_readable_name="Small Model",
            is_active=True,
            system_prompt="",
            tools=[],
            max_token_context=2400,
            provider=LLMProvider(
                hrid="small-provider",
                base_url="https://www.external-ai-service.com/",
                api_key="test-api-key",
            ),
        ),
    }


def _post(api_client, conversation, text):
    api_client.force_login(conversation.owner)
    return api_client.post(
        f"/api/v1.0/chats/{conversation.pk}/conversation/",
        {"messages": [{"id": "m1", "role": "user", "parts": [{"type": "text", "text": text}]}]},
        format="json",
    )


def test_message_over_budget_is_refused(api_client):
    conversation = ChatConversationFactory()

    response = _post(api_client, conversation, "hello " * 1000)

    assert response.status_code == status.HTTP_400_BAD_REQUEST
    assert response.json() == {"error": "message_too_long", "max_tokens": EXPECTED_BUDGET}
    conversation.refresh_from_db()
    assert conversation.pydantic_messages == []


def test_text_parts_are_summed(api_client):
    """Several text parts that each fit but together exceed the budget are refused."""
    conversation = ChatConversationFactory()
    api_client.force_login(conversation.owner)

    response = api_client.post(
        f"/api/v1.0/chats/{conversation.pk}/conversation/",
        {
            "messages": [
                {
                    "id": "m1",
                    "role": "user",
                    "parts": [{"type": "text", "text": "hello " * 150}] * 2,
                }
            ]
        },
        format="json",
    )

    assert response.status_code == status.HTTP_400_BAD_REQUEST
    assert response.json()["error"] == "message_too_long"
