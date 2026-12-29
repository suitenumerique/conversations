"""Unit tests for chat conversation actions with document search RAG functionality."""

# pylint: disable=too-many-lines
import dataclasses
import json
import logging
from io import BytesIO
from pathlib import Path
from unittest import mock
from unittest.mock import ANY

from django.core.files.storage import default_storage
from django.utils import formats, timezone

import httpx
import pytest
import respx
from dirty_equals import IsUUID
from freezegun import freeze_time
from pydantic_ai.messages import ModelMessage, ModelResponse, TextPart
from pydantic_ai.models.function import AgentInfo, DeltaToolCall, FunctionModel
from rest_framework import status

from core.feature_flags.flags import FeatureToggle

from chat.agents.conversation import PREVENT_URL_HALLUCINATION_INSTRUCTION
from chat.agents.summarize import SummarizationAgent
from chat.ai_sdk_types import (
    FileUIPart,
    SourceUrlUIPart,
    TextUIPart,
    ToolUIPart,
    UIMessage,
)
from chat.constants import ACCESS_TOOL_CALL_ONLY
from chat.factories import ChatConversationAttachmentFactory, ChatConversationFactory
from chat.tests.utils import replace_uuids_with_placeholder

# enable database transactions for tests:
# transaction=True ensures that the data are available in the database
# in other threads
pytestmark = pytest.mark.django_db(transaction=True)


def _assert_document_instructions(
    instructions: str,
    today_prompt_date: str,
    expected_title: str,
    *,
    expected_info: str | None = None,
) -> None:
    """Assert document instruction format and payload fields."""
    assert f"{today_prompt_date}\n\nAnswer in english." in instructions
    assert PREVENT_URL_HALLUCINATION_INSTRUCTION in instructions
    assert "User documents are attached to this conversation." in instructions
    assert "consider them already available" in instructions
    assert "List of documents attached to this conversation:\n" in instructions

    _, _, payload_text = instructions.partition(
        "List of documents attached to this conversation:\n"
    )
    payload = json.loads(payload_text)
    assert payload["documents_order"] == "newest_to_oldest"
    assert len(payload["documents"]) == 1

    doc = payload["documents"][0]
    assert doc["document_id"]
    assert doc["title"] == expected_title
    assert doc["access"] == ACCESS_TOOL_CALL_ONLY
    assert doc["content"] is None
    assert doc["info"] == expected_info


@pytest.fixture(autouse=True)
def ai_settings(settings):
    """Fixture to set AI service URLs for testing."""
    # enable on rag document search tool
    settings.RAG_DOCUMENT_SEARCH_BACKEND = (
        "chat.agent_rag.document_rag_backends.albert_rag_backend.AlbertRagBackend"
    )
    settings.AI_AGENT_INSTRUCTIONS = "You are a helpful test assistant :)"

    return settings


@pytest.fixture(name="sample_pdf_content")
def fixture_sample_pdf_content():
    """Create a dummy PDF content as BytesIO."""
    # This is a simple, valid one-page PDF content.
    pdf_data = (
        b"%PDF-1.4\n1 0 obj\n<< /Type /Catalog /Pages 2 0 R >>\nendobj\n"
        b"2 0 obj\n<< /Type /Pages /Kids [3 0 R] /Count 1 >>\nendobj\n"
        b"3 0 obj\n<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] "
        b"/Contents 4 0 R /Resources <<>> >>\nendobj\n"
        b"4 0 obj\n<< /Length 35 >>\nstream\nBT /F1 24 Tf 100 700 Td (Hello PDF) "
        b"Tj ET\nendstream\nendobj\n"
        b"xref\n0 5\n0000000000 65535 f \n0000000010 00000 n \n0000000062 00000 n \n"
        b"0000000118 00000 n \n0000000210 00000 n \n"
        b"trailer\n<< /Size 5 /Root 1 0 R >>\nstartxref\n288\n%%EOF"
    )
    return BytesIO(pdf_data)


@pytest.fixture(name="sample_odt_content")
def fixture_sample_odt_content():
    """Load a valid ODT file as BytesIO."""
    fixtures_dir = Path(__file__).parents[3] / "agent_rag" / "document_converter" / "fixtures"
    return BytesIO((fixtures_dir / "sample.odt").read_bytes())


@pytest.fixture(name="mock_document_api")
def fixture_mock_document_api():
    """Fixture to mock the Albert API endpoints."""
    # Mock collection creation

    document_name = "sample.pdf"
    document_content = "This is the content of the PDF."
    prompt_tokens = 10
    completion_tokens = 20
    search_method = "semantic"
    search_score = 0.9

    respx.post("https://albert.api.etalab.gouv.fr/v1/collections").mock(
        return_value=httpx.Response(
            status.HTTP_200_OK, json={"id": "123", "name": "test-collection"}
        )
    )

    # Mock PDF parsing
    respx.post("https://albert.api.etalab.gouv.fr/v1/ocr").mock(
        return_value=httpx.Response(
            status.HTTP_200_OK, json={"pages": [{"markdown": "This is the content of the PDF."}]}
        )
    )

    # Mock document upload
    respx.post("https://albert.api.etalab.gouv.fr/v1/documents").mock(
        return_value=httpx.Response(status.HTTP_201_CREATED, json={"id": 456})
    )

    # Mock document search. AlbertRagBackend.asearch calls this endpoint via
    # httpx -> intercepted by respx.
    search_response_body = {
        "data": [
            {
                "method": search_method,
                "chunk": {
                    "id": 123,
                    "content": document_content,
                    "metadata": {"document_name": document_name},
                },
                "score": search_score,
            }
        ],
        "usage": {"prompt_tokens": prompt_tokens, "completion_tokens": completion_tokens},
    }
    respx.post("https://albert.api.etalab.gouv.fr/v1/search").mock(
        return_value=httpx.Response(status.HTTP_200_OK, json=search_response_body)
    )

    # Mock document indexing (Find API)
    respx.post("https://app-find/api/v1.0/documents/index/").mock(
        return_value=httpx.Response(status.HTTP_200_OK, json={"id": "456", "status": "indexed"})
    )

    # Mock document search (Find API)
    respx.post("https://app-find/api/v1.0/documents/search/").mock(
        return_value=httpx.Response(
            status.HTTP_200_OK,
            json=[
                {
                    "_source": {
                        "title.fr": document_name,
                        "content.fr": document_content,
                    },
                    "_score": search_score,
                }
            ],
        )
    )


@pytest.fixture(name="mock_odt_document_api")
def fixture_mock_odt_document_api():
    """Fixture to mock the Albert API endpoints."""
    # Mock collection creation

    document_name = "sample.odt"
    document_content = "This is the content of the ODT."
    prompt_tokens = 10
    completion_tokens = 20
    search_method = "semantic"
    search_score = 0.9

    respx.post("https://albert.api.etalab.gouv.fr/v1/collections").mock(
        return_value=httpx.Response(
            status.HTTP_200_OK, json={"id": "123", "name": "test-collection"}
        )
    )

    # Mock PDF parsing
    respx.post("https://albert.api.etalab.gouv.fr/v1/ocr").mock(
        return_value=httpx.Response(
            status.HTTP_200_OK, json={"pages": [{"markdown": "This is the content of the ODT."}]}
        )
    )

    # Mock document upload
    respx.post("https://albert.api.etalab.gouv.fr/v1/documents").mock(
        return_value=httpx.Response(status.HTTP_201_CREATED, json={"id": 456})
    )

    # Mock document search (sync via responses, async via respx).
    search_response_body = {
        "data": [
            {
                "method": search_method,
                "chunk": {
                    "id": 123,
                    "content": document_content,
                    "metadata": {"document_name": document_name},
                },
                "score": search_score,
            }
        ],
        "usage": {"prompt_tokens": prompt_tokens, "completion_tokens": completion_tokens},
    }
    respx.post("https://albert.api.etalab.gouv.fr/v1/search").mock(
        return_value=httpx.Response(status.HTTP_200_OK, json=search_response_body)
    )

    # Mock document indexing (Find API)
    respx.post("https://app-find/api/v1.0/documents/index/").mock(
        return_value=httpx.Response(status.HTTP_200_OK, json={"id": "456", "status": "indexed"})
    )

    # Mock document search (Find API)
    respx.post("https://app-find/api/v1.0/documents/search/").mock(
        return_value=httpx.Response(
            status.HTTP_200_OK,
            json=[
                {
                    "_source": {
                        "title.fr": document_name,
                        "content.fr": document_content,
                    },
                    "_score": search_score,
                }
            ],
        )
    )


@pytest.fixture(name="mock_summarization_agent")
def fixture_mock_summarization_agent():
    """Mock the SummarizationAgent to return a fixed summary."""

    def summarization_model(_messages: list[ModelMessage], _info: AgentInfo):
        """Mock summarization model function."""
        return ModelResponse(parts=[TextPart(content="The document discusses various topics.")])

    @dataclasses.dataclass(init=False)
    class SummarizationAgentMock(SummarizationAgent):
        """Mocked SummarizationAgent using a FunctionModel."""

        def __init__(self, **kwargs):
            """Override the model with a FunctionModel."""
            super().__init__(**kwargs)
            self._model = FunctionModel(function=summarization_model)  # pylint: disable=protected-access

    with mock.patch("chat.tools.document_summarize.SummarizationAgent", new=SummarizationAgentMock):
        yield


@pytest.fixture(name="mock_openai_stream")
@freeze_time("2025-07-25T10:36:35.297675Z")
def fixture_mock_openai_stream(httpx2_mock):
    """
    Fixture to mock the OpenAI stream response for document search queries.
    """
    openai_stream = (
        "data: "
        + json.dumps(
            {
                "id": "chatcmpl-1234567890",
                "created": timezone.make_naive(timezone.now()).timestamp(),
                "choices": [
                    {
                        "delta": {"content": "From the document, I can see that "},
                        "index": 0,
                        "finish_reason": None,
                    }
                ],
                "object": "chat.completion.chunk",
            }
        )
        + "\n\n"
        "data: "
        + json.dumps(
            {
                "id": "chatcmpl-1234567890",
                "created": timezone.make_naive(timezone.now()).timestamp(),
                "choices": [
                    {
                        "delta": {"content": "it says 'Hello PDF'."},
                        "index": 0,
                        "finish_reason": "stop",
                    }
                ],
                "object": "chat.completion.chunk",
                "usage": {
                    "prompt_tokens": 150,
                    "completion_tokens": 25,
                    "total_tokens": 175,
                },
            }
        )
        + "\n\n"
        "data: [DONE]\n\n"
    )

    async def mock_stream():
        for line in openai_stream.splitlines(keepends=True):
            yield line.encode()

    route = httpx2_mock.post("https://www.external-ai-service.com/chat/completions").mock(
        return_value=httpx.Response(200, stream=mock_stream())
    )

    return route


@respx.mock
@respx.mock
@freeze_time()
def test_post_conversation_with_document_upload(
    # pylint: disable=too-many-arguments,too-many-positional-arguments
    api_client,
    mock_document_api,  # pylint: disable=unused-argument
    sample_pdf_content,
    today_prompt_date,
    mock_ai_agent_service,
):
    """
    Test POST to /api/v1/chats/{pk}/conversation/ with a PDF document.
    """
    chat_conversation = ChatConversationFactory(owner__language="en-us")
    api_client.force_authenticate(user=chat_conversation.owner)

    file_path = f"{chat_conversation.pk}/sample.pdf"
    ChatConversationAttachmentFactory(  # Must be created by frontend
        conversation=chat_conversation,
        uploaded_by=chat_conversation.owner,
        key=file_path,
        file_name="sample.pdf",
        content_type="application/pdf",
    )
    default_storage.save(file_path, sample_pdf_content)
    document_url = f"/media-key/{chat_conversation.pk}/sample.pdf"

    message = UIMessage(
        id="1",
        role="user",
        content="What does the document say?",
        parts=[
            TextUIPart(
                text="What does the document say?",
                type="text",
            ),
            FileUIPart(
                type="file", filename="sample.pdf", mediaType="application/pdf", url=document_url
            ),
        ],
    )

    async def agent_model(messages: list[ModelMessage], _info: AgentInfo):
        if len(messages) == 1:
            yield {
                0: DeltaToolCall(
                    name="document_search_rag",
                    json_args='{"query": "What does the document say?"}',
                )
            }
        else:
            yield "From the document, I can see that it says 'Hello PDF'."

    # Use the fixture with FunctionModel
    with mock_ai_agent_service(FunctionModel(stream_function=agent_model)):
        response = api_client.post(
            f"/api/v1.0/chats/{chat_conversation.pk}/conversation/",
            data={"message": message.model_dump(mode="json")},
            format="json",
        )

    assert response.status_code == status.HTTP_200_OK
    assert response.get("Content-Type") == "text/event-stream"
    assert response.get("x-vercel-ai-ui-message-stream") == "v1"
    assert response.streaming

    # Wait for the streaming content to be fully received
    response_content = b"".join(response.streaming_content).decode("utf-8")

    # Replace UUIDs with placeholders for assertion
    response_content = replace_uuids_with_placeholder(response_content)

    assert response_content == (
        'data: {"type":"start","messageId":"<mocked_uuid>"}\n\n'
        'data: {"type":"tool-input-available","toolCallId":"XXX","toolName":"document_parsing'
        '","input":{"documents":[{"identifier":"sample.pdf"}]}}\n\n'
        'data: {"type":"tool-output-available","toolCallId":"XXX","output":{"state":"done"}}'
        "\n\n"
        'data: {"type":"tool-input-start","toolCallId":"pyd_ai_YYY","toolName":"document_sear'
        'ch_rag"}\n\n'
        'data: {"type":"tool-input-available","toolCallId":"pyd_ai_YYY","toolName":"document_'
        'search_rag","input":{"query":"What does the document say?"}}\n\n'
        'data: {"type":"source-url","sourceId":"<mocked_uuid>","url":"sample.pdf"}\n\n'
        'data: {"type":"tool-output-available","toolCallId":"pyd_ai_YYY","output":[{"url":"sa'
        'mple.pdf","content":"This is the content of the PDF.","score":0.9}]}\n\n'
        'data: {"type":"text-start","id":"0"}\n\n'
        'data: {"type":"text-delta","id":"0","delta":"From the document, I can see that it sa'
        "ys 'Hello PDF'.\"}\n\n"
        'data: {"type":"text-end","id":"0"}\n\n'
        'data: {"type":"finish","messageMetadata":{"usage":{"promptTokens":100,"completionTok'
        'ens":20,"co2Impact":0.0}}}\n\n'
        "data: [DONE]\n\n"
    )

    # Check that the conversation was updated
    chat_conversation.refresh_from_db()
    assert len(chat_conversation.messages) == 2

    assert chat_conversation.messages[0].id == IsUUID(4)
    assert chat_conversation.messages[0] == UIMessage(
        id=chat_conversation.messages[0].id,
        createdAt=timezone.now(),
        content="What does the document say?",
        role="user",
        parts=[TextUIPart(type="text", text="What does the document say?")],
    )

    assert chat_conversation.messages[1].id == IsUUID(4)
    assert chat_conversation.messages[1] == UIMessage(
        id=chat_conversation.messages[1].id,
        createdAt=timezone.now(),
        content="From the document, I can see that it says 'Hello PDF'.",
        role="assistant",
        parts=[
            ToolUIPart(
                type="tool-document_search_rag",
                toolCallId=chat_conversation.messages[1].parts[0].toolCallId,
                state="input-available",
                input={"query": "What does the document say?"},
            ),
            TextUIPart(type="text", text="From the document, I can see that it says 'Hello PDF'."),
            SourceUrlUIPart(
                type="source-url",
                sourceId=chat_conversation.messages[1].parts[2].sourceId,
                url="sample.pdf",
            ),
        ],
    )

    timezone_now = timezone.now().isoformat().replace("+00:00", "Z")
    _formatted_date = formats.date_format(timezone.now(), "l d/m/Y", use_l10n=False)

    assert len(chat_conversation.pydantic_messages) == 4

    _run_id = chat_conversation.pydantic_messages[0]["run_id"]
    instruction_0 = chat_conversation.pydantic_messages[0]["instructions"]
    _assert_document_instructions(instruction_0, today_prompt_date, "sample.pdf")

    assert chat_conversation.pydantic_messages[0] == {
        "conversation_id": ANY,
        "instructions": instruction_0,
        "kind": "request",
        "metadata": None,
        "parts": [
            {
                "content": ["What does the document say?"],
                "part_kind": "user-prompt",
                "timestamp": timezone_now,
            },
        ],
        "run_id": _run_id,
        "state": "complete",
        "timestamp": timezone_now,
    }
    assert chat_conversation.pydantic_messages[1] == {
        "conversation_id": ANY,
        "finish_reason": None,
        "kind": "response",
        "metadata": None,
        "model_name": "function::agent_model",
        "parts": [
            {
                "args": '{"query": "What does the document say?"}',
                "id": None,
                "part_kind": "tool-call",
                "tool_call_id": chat_conversation.pydantic_messages[1]["parts"][0]["tool_call_id"],
                "tool_kind": None,
                "ui_visibility": None,
                "tool_name": "document_search_rag",
                "provider_details": None,
                "provider_name": None,
            }
        ],
        "provider_details": None,
        "provider_name": None,
        "provider_response_id": None,
        "provider_url": None,
        "state": "complete",
        "timestamp": timezone_now,
        "usage": {
            "audio_seconds": 0.0,
            "cache_audio_read_tokens": 0,
            "cache_write_1h_tokens": 0,
            "cache_read_tokens": 0,
            "cache_write_tokens": 0,
            "cost": None,
            "details": {},
            "input_audio_tokens": 0,
            "input_tokens": 50,
            "output_audio_tokens": 0,
            "output_reasoning_tokens": 0,
            "output_tokens": 8,
        },
        "run_id": _run_id,
        "workspace_ref": None,
        "model_id": "function:function::agent_model",
        "canonical_system": None,
        "history_digest": None,
        "failed_attempts": None,
        "pricing_provider": None,
        "request_timestamp": timezone_now,
        "duration": "PT0S",
    }
    instruction_2 = chat_conversation.pydantic_messages[2]["instructions"]
    _assert_document_instructions(instruction_2, today_prompt_date, "sample.pdf")
    assert chat_conversation.pydantic_messages[2] == {
        "conversation_id": ANY,
        "instructions": instruction_2,
        "kind": "request",
        "metadata": None,
        "parts": [
            {
                "content": [
                    {
                        "content": "This is the content of the PDF.",
                        "score": 0.9,
                        "url": "sample.pdf",
                    }
                ],
                "metadata": {"sources": ["sample.pdf"]},
                "outcome": "success",
                "part_kind": "tool-return",
                "answered_by": None,
                "timestamp": timezone_now,
                "tool_call_id": chat_conversation.pydantic_messages[2]["parts"][0]["tool_call_id"],
                "tool_kind": None,
                "ui_visibility": None,
                "retry": None,
                "content_file_digests": [],
                "tool_name": "document_search_rag",
            }
        ],
        "run_id": _run_id,
        "state": "complete",
        "timestamp": timezone_now,
    }
    assert chat_conversation.pydantic_messages[3] == {
        "conversation_id": ANY,
        "finish_reason": None,
        "kind": "response",
        "metadata": None,
        "model_name": "function::agent_model",
        "parts": [
            {
                "content": "From the document, I can see that it says 'Hello PDF'.",
                "id": None,
                "part_kind": "text",
                "citations": None,
                "provider_details": None,
                "provider_name": None,
            }
        ],
        "provider_details": None,
        "provider_name": None,
        "provider_response_id": None,
        "provider_url": None,
        "state": "complete",
        "timestamp": timezone_now,
        "usage": {
            "audio_seconds": 0.0,
            "cache_audio_read_tokens": 0,
            "cache_write_1h_tokens": 0,
            "cache_read_tokens": 0,
            "cache_write_tokens": 0,
            "cost": None,
            "details": {},
            "input_audio_tokens": 0,
            "input_tokens": 50,
            "output_audio_tokens": 0,
            "output_reasoning_tokens": 0,
            "output_tokens": 12,
        },
        "run_id": _run_id,
        "workspace_ref": None,
        "model_id": "function:function::agent_model",
        "canonical_system": None,
        "history_digest": None,
        "failed_attempts": None,
        "pricing_provider": None,
        "request_timestamp": timezone_now,
        "duration": "PT0S",
    }


@respx.mock
@respx.mock
@freeze_time("2025-07-25T10:36:35.297675Z")
def test_post_conversation_with_document_upload_feature_disabled(
    # pylint: disable=too-many-arguments,too-many-positional-arguments
    api_client,
    caplog,
    mock_openai_stream,  # pylint: disable=unused-argument
    feature_flags,
):
    """
    Test POST to /api/v1/chats/{pk}/conversation/ with a PDF document while feature is disabled.
    """
    feature_flags.web_search = FeatureToggle.DISABLED
    feature_flags.document_upload = FeatureToggle.DISABLED
    caplog.set_level(logging.WARNING)

    chat_conversation = ChatConversationFactory()
    api_client.force_authenticate(user=chat_conversation.owner)

    # Feature disabled: the document is ignored before any parsing or storage
    # read, so no attachment row or stored object is needed - only a valid
    # `/media-key/` reference on the message.
    document_url = f"/media-key/{chat_conversation.pk}/sample.pdf"

    message = UIMessage(
        id="1",
        role="user",
        content="What does the document say?",
        parts=[
            TextUIPart(
                text="What does the document say?",
                type="text",
            ),
            FileUIPart(
                type="file", filename="sample.pdf", mediaType="application/pdf", url=document_url
            ),
        ],
    )

    response = api_client.post(
        f"/api/v1.0/chats/{chat_conversation.pk}/conversation/",
        data={"message": message.model_dump(mode="json")},
        format="json",
    )

    assert response.status_code == status.HTTP_200_OK
    assert response.get("Content-Type") == "text/event-stream"
    assert response.get("x-vercel-ai-ui-message-stream") == "v1"
    assert response.streaming

    # Wait for the streaming content to be fully received
    response_content = b"".join(response.streaming_content).decode("utf-8")

    # Replace UUIDs with placeholders for assertion
    response_content = replace_uuids_with_placeholder(response_content)
    assert response_content == (
        'data: {"type":"start","messageId":"<mocked_uuid>"}\n\n'
        'data: {"type":"text-start","id":"0"}\n\n'
        'data: {"type":"text-delta","id":"0","delta":"From the document, I can see that "}\n'
        "\n"
        'data: {"type":"text-delta","id":"0","delta":"it says \'Hello PDF\'."}\n\n'
        'data: {"type":"text-end","id":"0"}\n\n'
        'data: {"type":"finish","messageMetadata":{"usage":{"promptTokens":150,"completionTok'
        'ens":25,"co2Impact":0.0}}}\n\n'
        "data: [DONE]\n\n"
    )
    # This behavior must be improved in the future to inform the user properly
    assert "input_documents_ignored_upload_disabled" in caplog.text


@respx.mock
@respx.mock
@freeze_time()
def test_post_conversation_with_document_upload_summarize(  # pylint: disable=too-many-arguments,too-many-positional-arguments  # noqa: PLR0913, PLR0917
    api_client,
    mock_document_api,  # pylint: disable=unused-argument
    sample_pdf_content,
    today_prompt_date,
    mock_ai_agent_service,
    mock_summarization_agent,  # pylint: disable=unused-argument
):
    """
    Test POST to /api/v1/chats/{pk}/conversation/ with a PDF document.
    """
    chat_conversation = ChatConversationFactory(owner__language="en-us")
    api_client.force_authenticate(user=chat_conversation.owner)

    file_path = f"{chat_conversation.pk}/sample.pdf"
    ChatConversationAttachmentFactory(  # Must be created by frontend
        conversation=chat_conversation,
        uploaded_by=chat_conversation.owner,
        key=file_path,
        file_name="sample.pdf",
        content_type="application/pdf",
    )
    default_storage.save(file_path, sample_pdf_content)
    document_url = f"/media-key/{chat_conversation.pk}/sample.pdf"

    message = UIMessage(
        id="1",
        role="user",
        content="Make a summary of this document.",
        parts=[
            TextUIPart(
                text="Make a summary of this document.",
                type="text",
            ),
            FileUIPart(
                type="file", filename="sample.pdf", mediaType="application/pdf", url=document_url
            ),
        ],
    )

    async def agent_model(messages: list[ModelMessage], _info: AgentInfo):
        if len(messages) == 1:
            yield {
                0: DeltaToolCall(
                    name="summarize",
                    json_args="{}",
                )
            }
        else:
            yield "The document discusses various topics."

    # Use the fixture with FunctionModel
    with mock_ai_agent_service(FunctionModel(stream_function=agent_model)):
        response = api_client.post(
            f"/api/v1.0/chats/{chat_conversation.pk}/conversation/",
            data={"message": message.model_dump(mode="json")},
            format="json",
        )

    assert response.status_code == status.HTTP_200_OK
    assert response.get("Content-Type") == "text/event-stream"
    assert response.get("x-vercel-ai-ui-message-stream") == "v1"
    assert response.streaming

    # Wait for the streaming content to be fully received
    response_content = b"".join(response.streaming_content).decode("utf-8")

    # Replace UUIDs with placeholders for assertion
    response_content = replace_uuids_with_placeholder(response_content)

    assert response_content == (
        'data: {"type":"start","messageId":"<mocked_uuid>"}\n\n'
        'data: {"type":"tool-input-available","toolCallId":"XXX","toolName":"document_parsing'
        '","input":{"documents":[{"identifier":"sample.pdf"}]}}\n\n'
        'data: {"type":"tool-output-available","toolCallId":"XXX","output":{"state":"done"}}'
        "\n\n"
        'data: {"type":"tool-input-start","toolCallId":"pyd_ai_YYY","toolName":"summarize"}\n'
        "\n"
        'data: {"type":"tool-input-available","toolCallId":"pyd_ai_YYY","toolName":"summarize'
        '","input":{}}\n\n'
        'data: {"type":"source-url","sourceId":"<mocked_uuid>","url":"sample.pdf.md"}\n\n'
        'data: {"type":"tool-output-available","toolCallId":"pyd_ai_YYY","output":"The docume'
        'nt discusses various topics."}\n\n'
        'data: {"type":"text-start","id":"0"}\n\n'
        'data: {"type":"text-delta","id":"0","delta":"The document discusses various topics."'
        "}\n\n"
        'data: {"type":"text-end","id":"0"}\n\n'
        'data: {"type":"finish","messageMetadata":{"usage":{"promptTokens":349,"completionTok'
        'ens":19,"co2Impact":0.0}}}\n\n'
        "data: [DONE]\n\n"
    )

    # Check that the conversation was updated
    chat_conversation.refresh_from_db()
    assert len(chat_conversation.messages) == 2

    assert chat_conversation.messages[0].id == IsUUID(4)
    assert chat_conversation.messages[0] == UIMessage(
        id=chat_conversation.messages[0].id,
        createdAt=timezone.now(),
        content="Make a summary of this document.",
        role="user",
        parts=[TextUIPart(type="text", text="Make a summary of this document.")],
    )

    assert chat_conversation.messages[1].id == IsUUID(4)
    assert chat_conversation.messages[1] == UIMessage(
        id=chat_conversation.messages[1].id,
        createdAt=timezone.now(),
        content="The document discusses various topics.",
        role="assistant",
        parts=[
            ToolUIPart(
                type="tool-summarize",
                toolCallId=chat_conversation.messages[1].parts[0].toolCallId,
                state="input-available",
                input={},
            ),
            TextUIPart(type="text", text="The document discusses various topics."),
            SourceUrlUIPart(
                type="source-url",
                sourceId=chat_conversation.messages[1].parts[2].sourceId,
                url="sample.pdf.md",
            ),
        ],
    )

    timezone_now = timezone.now().isoformat().replace("+00:00", "Z")
    _formatted_date = formats.date_format(timezone.now(), "l d/m/Y", use_l10n=False)

    assert len(chat_conversation.pydantic_messages) == 4

    _run_id = chat_conversation.pydantic_messages[0]["run_id"]
    instruction_0 = chat_conversation.pydantic_messages[0]["instructions"]
    _assert_document_instructions(instruction_0, today_prompt_date, "sample.pdf")
    assert chat_conversation.pydantic_messages[0] == {
        "conversation_id": ANY,
        "instructions": instruction_0,
        "kind": "request",
        "metadata": None,
        "parts": [
            {
                "content": ["Make a summary of this document."],
                "part_kind": "user-prompt",
                "timestamp": timezone_now,
            },
        ],
        "run_id": _run_id,
        "state": "complete",
        "timestamp": timezone_now,
    }
    assert chat_conversation.pydantic_messages[1] == {
        "conversation_id": ANY,
        "finish_reason": None,
        "kind": "response",
        "metadata": None,
        "model_name": "function::agent_model",
        "parts": [
            {
                "args": "{}",
                "id": None,
                "part_kind": "tool-call",
                "tool_call_id": chat_conversation.pydantic_messages[1]["parts"][0]["tool_call_id"],
                "tool_kind": None,
                "ui_visibility": None,
                "tool_name": "summarize",
                "provider_details": None,
                "provider_name": None,
            }
        ],
        "provider_details": None,
        "provider_name": None,
        "provider_response_id": None,
        "provider_url": None,
        "state": "complete",
        "timestamp": timezone_now,
        "usage": {
            "audio_seconds": 0.0,
            "cache_audio_read_tokens": 0,
            "cache_write_1h_tokens": 0,
            "cache_read_tokens": 0,
            "cache_write_tokens": 0,
            "cost": None,
            "details": {},
            "input_audio_tokens": 0,
            "input_tokens": 50,
            "output_audio_tokens": 0,
            "output_reasoning_tokens": 0,
            "output_tokens": 1,
        },
        "run_id": _run_id,
        "workspace_ref": None,
        "model_id": "function:function::agent_model",
        "canonical_system": None,
        "history_digest": None,
        "failed_attempts": None,
        "pricing_provider": None,
        "request_timestamp": timezone_now,
        "duration": "PT0S",
    }
    instruction_2 = chat_conversation.pydantic_messages[2]["instructions"]
    _assert_document_instructions(instruction_2, today_prompt_date, "sample.pdf")
    assert chat_conversation.pydantic_messages[2] == {
        "conversation_id": ANY,
        "instructions": instruction_2,
        "kind": "request",
        "metadata": None,
        "parts": [
            {
                "content": "The document discusses various topics.",
                "metadata": {"sources": ["sample.pdf.md"]},
                "outcome": "success",
                "part_kind": "tool-return",
                "answered_by": None,
                "timestamp": timezone_now,
                "tool_call_id": chat_conversation.pydantic_messages[2]["parts"][0]["tool_call_id"],
                "tool_kind": None,
                "ui_visibility": None,
                "retry": None,
                "tool_name": "summarize",
            }
        ],
        "run_id": _run_id,
        "state": "complete",
        "timestamp": timezone_now,
    }
    assert chat_conversation.pydantic_messages[3] == {
        "conversation_id": ANY,
        "finish_reason": None,
        "kind": "response",
        "metadata": None,
        "model_name": "function::agent_model",
        "parts": [
            {
                "content": "The document discusses various topics.",
                "id": None,
                "part_kind": "text",
                "citations": None,
                "provider_details": None,
                "provider_name": None,
            }
        ],
        "provider_details": None,
        "provider_name": None,
        "provider_response_id": None,
        "provider_url": None,
        "state": "complete",
        "timestamp": timezone_now,
        "usage": {
            "audio_seconds": 0.0,
            "cache_audio_read_tokens": 0,
            "cache_write_1h_tokens": 0,
            "cache_read_tokens": 0,
            "cache_write_tokens": 0,
            "cost": None,
            "details": {},
            "input_audio_tokens": 0,
            "input_tokens": 50,
            "output_audio_tokens": 0,
            "output_reasoning_tokens": 0,
            "output_tokens": 6,
        },
        "run_id": _run_id,
        "workspace_ref": None,
        "model_id": "function:function::agent_model",
        "canonical_system": None,
        "history_digest": None,
        "failed_attempts": None,
        "pricing_provider": None,
        "request_timestamp": timezone_now,
        "duration": "PT0S",
    }


@respx.mock
@respx.mock
@freeze_time()
def test_post_conversation_with_odt_document_upload(
    # pylint: disable=too-many-arguments,too-many-positional-arguments
    api_client,
    mock_odt_document_api,  # pylint: disable=unused-argument
    sample_odt_content,
    today_prompt_date,
    mock_ai_agent_service,
):
    """
    Test POST to /api/v1/chats/{pk}/conversation/ with an ODT document.
    """
    chat_conversation = ChatConversationFactory(owner__language="en-us")
    api_client.force_authenticate(user=chat_conversation.owner)

    file_path = f"{chat_conversation.pk}/sample.odt"
    ChatConversationAttachmentFactory(  # Must be created by frontend
        conversation=chat_conversation,
        uploaded_by=chat_conversation.owner,
        key=file_path,
        file_name="sample.odt",
        content_type="application/vnd.oasis.opendocument.text",
    )
    default_storage.save(file_path, sample_odt_content)
    document_url = f"/media-key/{chat_conversation.pk}/sample.odt"

    message = UIMessage(
        id="1",
        role="user",
        content="What does the document say?",
        parts=[
            TextUIPart(
                text="What does the document say?",
                type="text",
            ),
            FileUIPart(
                type="file",
                filename="sample.odt",
                mediaType="application/vnd.oasis.opendocument.text",
                url=document_url,
            ),
        ],
    )

    async def agent_model(messages: list[ModelMessage], _info: AgentInfo):
        if len(messages) == 1:
            yield {
                0: DeltaToolCall(
                    name="document_search_rag",
                    json_args='{"query": "What does the document say?"}',
                )
            }
        else:
            yield "From the document, I can see that it says 'Hello ODT'."

    # Use the fixture with FunctionModel
    with mock_ai_agent_service(FunctionModel(stream_function=agent_model)):
        response = api_client.post(
            f"/api/v1.0/chats/{chat_conversation.pk}/conversation/",
            data={"message": message.model_dump(mode="json")},
            format="json",
        )

    assert response.status_code == status.HTTP_200_OK
    assert response.get("Content-Type") == "text/event-stream"
    assert response.get("x-vercel-ai-ui-message-stream") == "v1"
    assert response.streaming

    # Wait for the streaming content to be fully received
    response_content = b"".join(response.streaming_content).decode("utf-8")

    # Replace UUIDs with placeholders for assertion
    response_content = replace_uuids_with_placeholder(response_content)

    assert response_content == (
        'data: {"type":"start","messageId":"<mocked_uuid>"}\n\n'
        'data: {"type":"tool-input-available","toolCallId":"XXX","toolName":"document_parsing'
        '","input":{"documents":[{"identifier":"sample.odt"}]}}\n\n'
        'data: {"type":"tool-output-available","toolCallId":"XXX","output":{"state":"done"}}'
        "\n\n"
        'data: {"type":"tool-input-start","toolCallId":"pyd_ai_YYY","toolName":"document_sear'
        'ch_rag"}\n\n'
        'data: {"type":"tool-input-available","toolCallId":"pyd_ai_YYY","toolName":"document_'
        'search_rag","input":{"query":"What does the document say?"}}\n\n'
        'data: {"type":"source-url","sourceId":"<mocked_uuid>","url":"sample.odt"}\n\n'
        'data: {"type":"tool-output-available","toolCallId":"pyd_ai_YYY","output":[{"url":"sa'
        'mple.odt","content":"This is the content of the ODT.","score":0.9}]}\n\n'
        'data: {"type":"text-start","id":"0"}\n\n'
        'data: {"type":"text-delta","id":"0","delta":"From the document, I can see that it sa'
        "ys 'Hello ODT'.\"}\n\n"
        'data: {"type":"text-end","id":"0"}\n\n'
        'data: {"type":"finish","messageMetadata":{"usage":{"promptTokens":100,"completionTok'
        'ens":20,"co2Impact":0.0}}}\n\n'
        "data: [DONE]\n\n"
    )

    # Check that the conversation was updated
    chat_conversation.refresh_from_db()
    assert len(chat_conversation.messages) == 2

    assert chat_conversation.messages[0].id == IsUUID(4)
    assert chat_conversation.messages[0] == UIMessage(
        id=chat_conversation.messages[0].id,
        createdAt=timezone.now(),
        content="What does the document say?",
        role="user",
        parts=[TextUIPart(type="text", text="What does the document say?")],
    )

    assert chat_conversation.messages[1].id == IsUUID(4)
    assert chat_conversation.messages[1] == UIMessage(
        id=chat_conversation.messages[1].id,
        createdAt=timezone.now(),
        content="From the document, I can see that it says 'Hello ODT'.",
        role="assistant",
        parts=[
            ToolUIPart(
                type="tool-document_search_rag",
                toolCallId=chat_conversation.messages[1].parts[0].toolCallId,
                state="input-available",
                input={"query": "What does the document say?"},
            ),
            TextUIPart(type="text", text="From the document, I can see that it says 'Hello ODT'."),
            SourceUrlUIPart(
                type="source-url",
                sourceId=chat_conversation.messages[1].parts[2].sourceId,
                url="sample.odt",
            ),
        ],
    )

    timezone_now = timezone.now().isoformat().replace("+00:00", "Z")
    _formatted_date = formats.date_format(timezone.now(), "l d/m/Y", use_l10n=False)

    assert len(chat_conversation.pydantic_messages) == 4

    _run_id = chat_conversation.pydantic_messages[0]["run_id"]
    instruction_0 = chat_conversation.pydantic_messages[0]["instructions"]
    _assert_document_instructions(instruction_0, today_prompt_date, "sample.odt")

    assert chat_conversation.pydantic_messages[0] == {
        "conversation_id": ANY,
        "instructions": instruction_0,
        "kind": "request",
        "metadata": None,
        "parts": [
            {
                "content": ["What does the document say?"],
                "part_kind": "user-prompt",
                "timestamp": timezone_now,
            },
        ],
        "run_id": _run_id,
        "state": "complete",
        "timestamp": timezone_now,
    }
    assert chat_conversation.pydantic_messages[1] == {
        "conversation_id": ANY,
        "finish_reason": None,
        "kind": "response",
        "metadata": None,
        "model_name": "function::agent_model",
        "parts": [
            {
                "args": '{"query": "What does the document say?"}',
                "id": None,
                "part_kind": "tool-call",
                "tool_call_id": chat_conversation.pydantic_messages[1]["parts"][0]["tool_call_id"],
                "tool_kind": None,
                "ui_visibility": None,
                "tool_name": "document_search_rag",
                "provider_details": None,
                "provider_name": None,
            }
        ],
        "provider_details": None,
        "provider_name": None,
        "provider_response_id": None,
        "provider_url": None,
        "state": "complete",
        "timestamp": timezone_now,
        "usage": {
            "audio_seconds": 0.0,
            "cache_audio_read_tokens": 0,
            "cache_write_1h_tokens": 0,
            "cache_read_tokens": 0,
            "cache_write_tokens": 0,
            "cost": None,
            "details": {},
            "input_audio_tokens": 0,
            "input_tokens": 50,
            "output_audio_tokens": 0,
            "output_reasoning_tokens": 0,
            "output_tokens": 8,
        },
        "run_id": _run_id,
        "workspace_ref": None,
        "model_id": "function:function::agent_model",
        "canonical_system": None,
        "history_digest": None,
        "failed_attempts": None,
        "pricing_provider": None,
        "request_timestamp": timezone_now,
        "duration": "PT0S",
    }
    instruction_2 = chat_conversation.pydantic_messages[2]["instructions"]
    _assert_document_instructions(instruction_2, today_prompt_date, "sample.odt")
    assert chat_conversation.pydantic_messages[2] == {
        "conversation_id": ANY,
        "instructions": instruction_2,
        "kind": "request",
        "metadata": None,
        "parts": [
            {
                "content": [
                    {
                        "content": "This is the content of the ODT.",
                        "score": 0.9,
                        "url": "sample.odt",
                    }
                ],
                "metadata": {"sources": ["sample.odt"]},
                "outcome": "success",
                "part_kind": "tool-return",
                "answered_by": None,
                "timestamp": timezone_now,
                "tool_call_id": chat_conversation.pydantic_messages[2]["parts"][0]["tool_call_id"],
                "tool_kind": None,
                "ui_visibility": None,
                "retry": None,
                "content_file_digests": [],
                "tool_name": "document_search_rag",
            }
        ],
        "run_id": _run_id,
        "state": "complete",
        "timestamp": timezone_now,
    }
    assert chat_conversation.pydantic_messages[3] == {
        "conversation_id": ANY,
        "finish_reason": None,
        "kind": "response",
        "metadata": None,
        "model_name": "function::agent_model",
        "parts": [
            {
                "content": "From the document, I can see that it says 'Hello ODT'.",
                "id": None,
                "part_kind": "text",
                "citations": None,
                "provider_details": None,
                "provider_name": None,
            }
        ],
        "provider_details": None,
        "provider_name": None,
        "provider_response_id": None,
        "provider_url": None,
        "state": "complete",
        "timestamp": timezone_now,
        "usage": {
            "audio_seconds": 0.0,
            "cache_audio_read_tokens": 0,
            "cache_write_1h_tokens": 0,
            "cache_read_tokens": 0,
            "cache_write_tokens": 0,
            "cost": None,
            "details": {},
            "input_audio_tokens": 0,
            "input_tokens": 50,
            "output_audio_tokens": 0,
            "output_reasoning_tokens": 0,
            "output_tokens": 12,
        },
        "run_id": _run_id,
        "workspace_ref": None,
        "model_id": "function:function::agent_model",
        "canonical_system": None,
        "history_digest": None,
        "failed_attempts": None,
        "pricing_provider": None,
        "request_timestamp": timezone_now,
        "duration": "PT0S",
    }
