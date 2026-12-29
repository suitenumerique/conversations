"""Unit tests for add_document_rag_search_tool_from_setting integration with AIAgentService."""

# pylint: disable=redefined-outer-name, protected-access

import pytest
from pydantic_ai.models.test import TestModel

from core.feature_flags.flags import FeatureToggle

from chat.clients.pydantic_ai import AIAgentService
from chat.factories import ChatConversationFactory, UserFactory
from chat.llm_configuration import LLModel, LLMProvider
from chat.tools.descriptions import (
    WEB_SEARCH_OFF_PROMPT,
    WEB_SEARCH_ON_PROMPT,
    WEB_SEARCH_UNAVAILABLE_PROMPT,
)

pytestmark = pytest.mark.django_db()


@pytest.fixture()
def _llm_config_with_websearch(settings):
    """Configure a single active model that includes the web search tool."""
    settings.LLM_CONFIGURATIONS = {
        "default-model": LLModel(
            hrid="default-model",
            model_name="amazing-llm",
            human_readable_name="Amazing LLM",
            is_active=True,
            icon=None,
            system_prompt="You are an amazing assistant.",
            tools=[],
            web_search="chat.tools.web_search_brave.web_search_brave_llm_context",
            provider=LLMProvider(
                hrid="unused",
                base_url="https://example.com",
                api_key="key",
            ),
        ),
    }


def test_smart_search_disabled_suppresses_tool_at_runtime(_llm_config_with_websearch):
    """
    When smart search is off, the tool must be suppressed at runtime.
    """
    user = UserFactory(allow_smart_web_search=False)
    conversation = ChatConversationFactory(owner=user)
    service = AIAgentService(conversation, user=user)

    assert service._is_smart_search_enabled is False
    assert service._is_web_search_enabled is True

    # Replicate what _run_agent does before calling the model
    if not service._is_smart_search_enabled and service._is_web_search_enabled:
        service._context_deps.web_search_enabled = False

    service._setup_web_search_tool()
    with service.conversation_agent.override(model=TestModel(), deps=service._context_deps):
        response = service.conversation_agent.run_sync("Search the web for something.")

    assert response.output == "success (no tool calls)"


def test_smart_search_enabled_tool_is_called(_llm_config_with_websearch):
    """
    When smart search is on, the tool must be invoked.
    """
    user = UserFactory(allow_smart_web_search=True)
    conversation = ChatConversationFactory(owner=user)
    service = AIAgentService(conversation, user=user)

    assert service._is_smart_search_enabled is True
    assert service._context_deps.web_search_enabled is True

    service._setup_web_search_tool()
    with service.conversation_agent.override(model=TestModel(), deps=service._context_deps):
        response = service.conversation_agent.run_sync("Search the web for something.")

    assert "web_search" in response.output


def test_force_websearch_overrides_smart_search_disabled(_llm_config_with_websearch):
    """
    When smart search is off, the tool must be enabled via force_web_search.
    """
    user = UserFactory(allow_smart_web_search=False)
    conversation = ChatConversationFactory(owner=user)
    service = AIAgentService(conversation, user=user)

    assert service._is_smart_search_enabled is False
    assert service._context_deps.web_search_enabled is False

    # Match _run_agent: register the tool first, then enable deps + forced prompt.
    service._setup_web_search_tool()
    service._setup_web_search(force_web_search=True)

    assert service.conversation_agent.is_web_search_configured() is True
    assert service._context_deps.web_search_enabled is True
    assert any(
        callable(sourced.instruction) and "web_search" in sourced.instruction()
        for sourced in service.conversation_agent._instructions
    )
    with service.conversation_agent.override(model=TestModel(), deps=service._context_deps):
        response = service.conversation_agent.run_sync("Search the web for something.")
        assert "web_search" in response.output


@pytest.mark.parametrize(
    ("smart_search", "force_web_search", "expected"),
    [
        (False, False, WEB_SEARCH_OFF_PROMPT),
        (True, False, WEB_SEARCH_ON_PROMPT),
        (False, True, WEB_SEARCH_ON_PROMPT),
    ],
)
def test_web_search_status_is_given_to_the_model(
    _llm_config_with_websearch, smart_search, force_web_search, expected
):
    """The model is told the status of the current message, which may have just changed."""
    user = UserFactory(allow_smart_web_search=smart_search)
    service = AIAgentService(ChatConversationFactory(owner=user), user=user)
    service._setup_web_search_tool()
    service._setup_web_search(force_web_search)

    with service.conversation_agent.override(
        model=TestModel(call_tools=[]), deps=service._context_deps
    ):
        response = service.conversation_agent.run_sync("Do you have web access?")

    instructions = response.all_messages()[0].instructions
    assert expected in instructions


@pytest.mark.parametrize("force_web_search", [False, True])
@pytest.mark.parametrize("missing", ["backend", "feature"])
def test_web_search_unavailable_is_given_to_the_model(
    _llm_config_with_websearch, settings, feature_flags, missing, force_web_search
):
    """Without a search backend or the feature, no user setting can turn web search on."""
    if missing == "backend":
        settings.LLM_CONFIGURATIONS["default-model"].web_search = None
    else:
        feature_flags.web_search = FeatureToggle.DISABLED
    user = UserFactory(allow_smart_web_search=True)
    service = AIAgentService(ChatConversationFactory(owner=user), user=user)
    service._setup_web_search_tool()
    service._setup_web_search(force_web_search)

    assert service._context_deps.web_search_enabled is False
    with service.conversation_agent.override(
        model=TestModel(call_tools=[]), deps=service._context_deps
    ):
        response = service.conversation_agent.run_sync("Do you have web access?")

    instructions = response.all_messages()[0].instructions
    assert WEB_SEARCH_UNAVAILABLE_PROMPT in instructions
    assert WEB_SEARCH_ON_PROMPT not in instructions
    assert WEB_SEARCH_OFF_PROMPT not in instructions
