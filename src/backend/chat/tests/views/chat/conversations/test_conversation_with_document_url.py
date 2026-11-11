"""Unit tests for chat conversation actions with document URL."""

import json
import uuid

# pylint: disable=too-many-lines
from io import BytesIO
from unittest.mock import ANY

from django.core.files.storage import default_storage
from django.utils import formats, timezone

import httpx
import pytest
import respx
from dirty_equals import IsUUID
from freezegun import freeze_time
from pydantic_ai import ModelRequest, RequestUsage
from pydantic_ai.messages import (
    DocumentUrl,
    ModelMessage,
    ModelResponse,
    TextPart,
    UserPromptPart,
)
from pydantic_ai.models.function import AgentInfo, FunctionModel
from rest_framework import status

from core.file_upload.enums import AttachmentStatus

from chat.agents.conversation import PREVENT_URL_HALLUCINATION_INSTRUCTION
from chat.ai_sdk_types import (
    FileUIPart,
    TextUIPart,
    UIMessage,
)
from chat.constants import ACCESS_TOOL_CALL_ONLY
from chat.factories import ChatConversationAttachmentFactory, ChatConversationFactory
from chat.tests.utils import replace_uuids_with_placeholder
from chat.tools.descriptions import (
    CALCULATE_SYSTEM_PROMPT,
    DOCUMENT_SEARCH_RAG_SYSTEM_PROMPT,
    DOCUMENT_SUMMARIZE_SYSTEM_PROMPT,
    SELF_DOCUMENTATION_SYSTEM_PROMPT,
    WEB_SEARCH_UNAVAILABLE_PROMPT,
)

# enable database transactions for tests:
# transaction=True ensures that the data are available in the database
# in other threads
pytestmark = pytest.mark.django_db(transaction=True)


def _expected_document_instructions(
    today_prompt_date: str,
    document_id: str | None = None,
    document_title: str | None = None,
    *,
    is_converted: bool = False,
    info: str | None = None,
) -> str:
    """Return expected concatenated system instructions for document conversations."""
    base = (
        "You are a helpful test assistant :)\n\n"
        f"{today_prompt_date}\n\n"
        "Answer in english.\n\n"
        f"{PREVENT_URL_HALLUCINATION_INSTRUCTION}\n\n"
        f"{SELF_DOCUMENTATION_SYSTEM_PROMPT}\n\n"
        f"{CALCULATE_SYSTEM_PROMPT}\n\n"
        f"{DOCUMENT_SEARCH_RAG_SYSTEM_PROMPT}\n\n"
        f"{DOCUMENT_SUMMARIZE_SYSTEM_PROMPT}\n\n"
        "[Internal context] User documents are attached to this conversation. "
        "Do not request re-upload of documents; consider them already available "
        "either here in context or via the internal store."
    )
    if not document_title or not document_id:
        return base
    normalized_title = document_title.removesuffix(".md") if is_converted else document_title
    # Payload for hybrid document context
    payload = {
        "documents_order": "newest_to_oldest",
        "documents": [
            {
                "document_id": document_id,
                "title": normalized_title,
                "access": ACCESS_TOOL_CALL_ONLY,
                "content": None,
                "info": info,
            }
        ],
        "note": (
            f"Documents marked '{ACCESS_TOOL_CALL_ONLY}' are accessible through "
            "tools like RAG search or summary. "
        ),
    }
    return (
        f"{base}\n\nList of documents attached to this conversation:\n"
        f"{json.dumps(payload, ensure_ascii=False, indent=2)}"
    )


def _assert_document_instructions(
    instructions: str,
    today_prompt_date: str,
    expected_title: str,
    *,
    expected_info: str | None = None,
) -> None:
    """Assert the document instruction payload shape without hardcoding document_id."""
    assert f"{today_prompt_date}\n\nAnswer in english." in instructions
    assert "User documents are attached to this conversation." in instructions
    assert "consider them already available" in instructions

    _, _, payload_text = instructions.partition(
        "List of documents attached to this conversation:\n"
    )
    payload = json.loads(payload_text)
    assert payload["documents_order"] == "newest_to_oldest"
    assert len(payload["documents"]) == 1
    document = payload["documents"][0]
    assert document["document_id"]
    assert document["title"] == expected_title
    assert document["access"] == ACCESS_TOOL_CALL_ONLY
    assert document["content"] is None
    assert document["info"] == expected_info


@pytest.fixture(autouse=True)
def ai_settings(settings):
    """Fixture to set AI service URLs for testing."""
    settings.RAG_DOCUMENT_SEARCH_BACKEND = (
        "chat.agent_rag.document_rag_backends.albert_rag_backend.AlbertRagBackend"
    )
    settings.AI_AGENT_INSTRUCTIONS = "You are a helpful test assistant :)"
    return settings


@pytest.fixture(name="sample_document_content")
def fixture_sample_document_content():
    """Create a dummy document content as bytes."""
    # This is a simple, valid 1x1 PDF content.
    return (
        b"%PDF-1.0\n1 0 obj<</Type/Catalog/Pages 2 0 R>>endobj 2 0 obj<</Type/Pages"
        b"/Count 1/Kids[3 0 R]>>endobj 3 0 obj<</Type/Page/MediaBox[0 0 3 3]>>"
        b"endobj\ntrailer<</Root 1 0 R>>"
    )


@respx.mock
@freeze_time()
def test_post_conversation_with_local_pdf_document_url(
    # pylint: disable=too-many-arguments,too-many-positional-arguments
    api_client,
    sample_document_content,
    today_prompt_date,
    mock_ai_agent_service,
):
    """
    Test POST to /api/v1/chats/{pk}/conversation/ with a document URL.
    """

    respx.post("https://albert.api.etalab.gouv.fr/v1/collections").mock(
        return_value=httpx.Response(200, json={"id": 123, "object": "collection"})
    )
    respx.post("https://albert.api.etalab.gouv.fr/v1/ocr").mock(
        return_value=httpx.Response(200, json={"pages": [{"markdown": "document content"}]})
    )
    respx.post("https://albert.api.etalab.gouv.fr/v1/documents").mock(
        return_value=httpx.Response(200, json={"id": "document_id", "object": "document"})
    )
    respx.post("https://app-find/api/v1.0/documents/index/").mock(return_value=httpx.Response(200))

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
    default_storage.save(f"{chat_conversation.pk}/sample.pdf", BytesIO(sample_document_content))
    document_url = f"/media-key/{chat_conversation.pk}/sample.pdf"

    message = UIMessage(
        id="1",
        role="user",
        content="What is in this document?",
        parts=[
            TextUIPart(
                text="What is in this document?",
                type="text",
            ),
            FileUIPart(
                type="file", filename="sample.pdf", mediaType="application/pdf", url=document_url
            ),
        ],
    )

    async def agent_model(messages: list[ModelMessage], _info: AgentInfo):
        assert len(messages) == 1
        assert messages[0] == ModelRequest(
            parts=[UserPromptPart(content=["What is in this document?"], timestamp=timezone.now())],
            instructions=messages[0].instructions,
            run_id=messages[0].run_id,
            conversation_id=messages[0].conversation_id,
            timestamp=timezone.now(),
        )
        _assert_document_instructions(messages[0].instructions, today_prompt_date, "sample.pdf")
        yield "This is a document about a single pixel."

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
        'data: {"type":"text-start","id":"0"}\n\n'
        'data: {"type":"text-delta","id":"0","delta":"This is a document about a single pixel'
        '."}\n\n'
        'data: {"type":"text-end","id":"0"}\n\n'
        'data: {"type":"finish","messageMetadata":{"usage":{"promptTokens":50,"completionToke'
        'ns":9,"co2Impact":0.0}}}\n\n'
        "data: [DONE]\n\n"
    )

    # Check that the conversation was updated
    chat_conversation.refresh_from_db()
    assert len(chat_conversation.messages) == 2

    assert chat_conversation.messages[0].id == IsUUID(4)
    assert chat_conversation.messages[0] == UIMessage(
        id=chat_conversation.messages[0].id,
        createdAt=timezone.now(),
        content="What is in this document?",
        experimental_attachments=None,  # We should fix this, but for now document appears in source
        role="user",
        parts=[
            TextUIPart(type="text", text="What is in this document?"),
        ],
    )

    assert chat_conversation.messages[1].id == IsUUID(4)
    assert chat_conversation.messages[1] == UIMessage(
        id=chat_conversation.messages[1].id,
        createdAt=timezone.now(),
        content="This is a document about a single pixel.",
        role="assistant",
        parts=[
            TextUIPart(type="text", text="This is a document about a single pixel."),
        ],
    )

    timestamp = timezone.now().strftime("%Y-%m-%dT%H:%M:%S.%fZ")
    _formatted_date = formats.date_format(timezone.now(), "l d/m/Y", use_l10n=False)

    _run_id = chat_conversation.pydantic_messages[0]["run_id"]
    instruction_0 = chat_conversation.pydantic_messages[0]["instructions"]
    _assert_document_instructions(instruction_0, today_prompt_date, "sample.pdf")
    assert chat_conversation.pydantic_messages == [
        {
            "conversation_id": ANY,
            "instructions": instruction_0,
            "kind": "request",
            "metadata": None,
            "parts": [
                {
                    "content": [
                        "What is in this document?",
                    ],
                    "part_kind": "user-prompt",
                    "timestamp": timestamp,
                },
            ],
            "run_id": _run_id,
            "state": "complete",
            "timestamp": timestamp,
        },
        {
            "conversation_id": ANY,
            "finish_reason": None,
            "kind": "response",
            "metadata": None,
            "model_name": "function::agent_model",
            "parts": [
                {
                    "content": "This is a document about a single pixel.",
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
            "timestamp": timestamp,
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
                "output_tokens": 9,
            },
            "run_id": _run_id,
            "workspace_ref": None,
            "model_id": "function:function::agent_model",
            "canonical_system": None,
            "history_digest": None,
            "failed_attempts": None,
            "pricing_provider": None,
            "request_timestamp": timestamp,
            "duration": "PT0S",
        },
    ]


@freeze_time()
def test_post_conversation_with_local_document_wrong_url(
    api_client,
    mock_ai_agent_service,
):
    """
    Test POST to /api/v1/chats/{pk}/conversation/ with a tampered URL.
    """
    chat_conversation = ChatConversationFactory(owner__language="en-us")
    api_client.force_authenticate(user=chat_conversation.owner)

    document_url = f"/media-key/{uuid.uuid4()}/sample.pdf"

    message = UIMessage(
        id="1",
        role="user",
        content="What is in this document?",
        parts=[
            TextUIPart(
                text="What is in this document?",
                type="text",
            ),
            FileUIPart(
                type="file", filename="sample.pdf", mediaType="application/pdf", url=document_url
            ),
        ],
    )

    async def agent_model(messages: list[ModelMessage], _info: AgentInfo):
        raise RuntimeError("LLM should not be called with tampered URL")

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
        'data: {"type":"tool-output-available","toolCallId":"XXX","output":{"state":"error","'
        'kind":"rag_error","error":"Document URL does not belong to the conversation."}}\n\n'
        'data: {"type":"finish","messageMetadata":{"usage":{"promptTokens":0,"completionToken'
        's":0,"co2Impact":0.0}}}\n\n'
        "data: [DONE]\n\n"
    )

    # The turn produced no answer, but it filed what it had: the question was
    # written to the chunk trail before the document was looked at, and the
    # early return closes the turn rather than leaving the trail behind.
    chat_conversation.refresh_from_db()
    assert [message.role for message in chat_conversation.messages] == ["user"]
    assert chat_conversation.stream_chunks.count() == 0


@freeze_time()
def test_post_conversation_with_remote_document_url(
    api_client,
    mock_ai_agent_service,
):
    """
    Test POST to /api/v1/chats/{pk}/conversation/ with a remote URL.
    """
    chat_conversation = ChatConversationFactory(owner__language="en-us")
    api_client.force_authenticate(user=chat_conversation.owner)

    document_url = "https://example.com/sample.pdf"

    message = UIMessage(
        id="1",
        role="user",
        content="What is in this document?",
        parts=[
            TextUIPart(
                text="What is in this document?",
                type="text",
            ),
            FileUIPart(
                type="file", filename="sample.pdf", mediaType="application/pdf", url=document_url
            ),
        ],
    )

    async def agent_model(messages: list[ModelMessage], _info: AgentInfo):
        raise RuntimeError("LLM should not be called with external URL")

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
        'data: {"type":"tool-output-available","toolCallId":"XXX","output":{"state":"error","'
        'kind":"rag_error","error":"External document URL are not accepted yet."}}\n\n'
        'data: {"type":"finish","messageMetadata":{"usage":{"promptTokens":0,"completionToken'
        's":0,"co2Impact":0.0}}}\n\n'
        "data: [DONE]\n\n"
    )

    # The turn produced no answer, but it filed what it had: the question was
    # written to the chunk trail before the document was looked at, and the
    # early return closes the turn rather than leaving the trail behind.
    chat_conversation.refresh_from_db()
    assert [message.role for message in chat_conversation.messages] == ["user"]
    assert chat_conversation.stream_chunks.count() == 0


@freeze_time("2025-10-18T20:48:20.286204Z")
def test_post_conversation_with_local_document_url_in_history(  # pylint: disable=too-many-arguments,too-many-positional-arguments
    api_client,
    mock_ai_agent_service,
):
    """
    Test POST to /api/v1/chats/{pk}/conversation/ with a document URL.
    """
    chat_conversation_pk = "0be55da5-8eb7-4dad-aa0f-fea454bd5809"
    document_url = f"/media-key/{chat_conversation_pk}/sample.pdf"
    formatted_date = formats.date_format(timezone.now(), "l d/m/Y", use_l10n=False)
    expected_instructions = (
        "You are a helpful test assistant :)\n\n"
        f"Today is {formatted_date}.\n\n"
        "Answer in english.\n\n"
        f"{PREVENT_URL_HALLUCINATION_INSTRUCTION}\n\n"
        f"{SELF_DOCUMENTATION_SYSTEM_PROMPT}\n\n"
        f"{CALCULATE_SYSTEM_PROMPT}\n\n"
        f"{WEB_SEARCH_UNAVAILABLE_PROMPT}"
    )

    chat_conversation = ChatConversationFactory(
        pk=chat_conversation_pk,
        owner__language="en-us",
        messages=[
            UIMessage(
                id=str(uuid.uuid4()),
                createdAt=timezone.now(),
                content="What is in this document?",
                role="user",
                parts=[
                    TextUIPart(type="text", text="What is in this document?"),
                    FileUIPart(
                        type="file",
                        filename="sample.pdf",
                        mediaType="application/pdf",
                        url=document_url,
                    ),
                ],
            ),
            UIMessage(
                id=str(uuid.uuid4()),
                createdAt=timezone.now(),
                content="This is a document about a single pixel.",
                role="assistant",
                parts=[
                    TextUIPart(type="text", text="This is a document about a single pixel."),
                ],
            ),
        ],
        pydantic_messages=[
            {
                "instructions": "",
                "kind": "request",
                "parts": [
                    {
                        "content": [
                            "What is in this document?",
                            {
                                "force_download": False,
                                "identifier": "sample.pdf",
                                "kind": "document-url",
                                "media_type": "application/pdf",
                                "url": document_url,
                                "vendor_metadata": None,
                            },
                        ],
                        "part_kind": "user-prompt",
                        "timestamp": "2025-10-18T20:48:20.286204Z",
                    },
                ],
            },
            {
                "finish_reason": None,
                "kind": "response",
                "model_name": "function::agent_model",
                "parts": [
                    {
                        "content": "This is a document about a single pixel.",
                        "id": None,
                        "part_kind": "text",
                        "citations": None,
                    }
                ],
                "provider_details": None,
                "provider_name": None,
                "provider_response_id": None,
                "timestamp": "2025-10-18T20:48:20.286204Z",
                "usage": {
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
                    "output_tokens": 9,
                },
            },
        ],
    )
    api_client.force_authenticate(user=chat_conversation.owner)
    ChatConversationAttachmentFactory(  # Must be created by frontend
        conversation=chat_conversation,
        uploaded_by=chat_conversation.owner,
        key=f"{chat_conversation.pk}/sample.pdf",
    )

    document_url = f"/media-key/{chat_conversation.pk}/sample.pdf"

    message = UIMessage(
        id="3",
        role="user",
        content="Give more details about this document.",
        parts=[
            TextUIPart(
                text="Give more details about this document.",
                type="text",
            ),
        ],
    )

    async def agent_model(messages: list[ModelMessage], _info: AgentInfo):
        presigned_url = messages[0].parts[0].content[1].url
        assert presigned_url.startswith(
            f"http://localhost:9000/conversations-media-storage/{chat_conversation.pk}/sample.pdf?"
        )
        assert presigned_url.find("X-Amz-Signature=") != -1
        assert presigned_url.find("X-Amz-Date=") != -1
        assert presigned_url.find("X-Amz-Expires=") != -1
        timestamp_now = timezone.now()

        assert messages == [
            ModelRequest(
                parts=[
                    UserPromptPart(
                        content=[
                            "What is in this document?",
                            DocumentUrl(
                                url=presigned_url,  # presigned URL in history
                                media_type="application/pdf",
                                identifier="sample.pdf",
                            ),
                        ],
                        timestamp=timestamp_now,
                    ),
                ],
                instructions="",
                run_id=messages[0].run_id,
            ),
            ModelResponse(
                parts=[TextPart(content="This is a document about a single pixel.")],
                usage=RequestUsage(input_tokens=50, output_tokens=9),
                model_name="function::agent_model",
                timestamp=timestamp_now,
                run_id=messages[1].run_id,
            ),
            ModelRequest(
                parts=[
                    UserPromptPart(
                        content=[
                            "Give more details about this document.",
                        ],
                        timestamp=timestamp_now,
                    )
                ],
                timestamp=timestamp_now,
                instructions=expected_instructions,
                run_id=messages[2].run_id,
                conversation_id=messages[2].conversation_id,
            ),
        ]
        yield "This is a document of square, very small and nice."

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
        'data: {"type":"text-start","id":"0"}\n\n'
        'data: {"type":"text-delta","id":"0","delta":"This is a document of square, very smal'
        'l and nice."}\n\n'
        'data: {"type":"text-end","id":"0"}\n\n'
        'data: {"type":"finish","messageMetadata":{"usage":{"promptTokens":50,"completionToke'
        'ns":11,"co2Impact":0.0}}}\n\n'
        "data: [DONE]\n\n"
    )

    # Check that the conversation was updated
    chat_conversation.refresh_from_db()
    assert len(chat_conversation.messages) == 2 + 2

    assert chat_conversation.messages[0].id == IsUUID(4)
    assert chat_conversation.messages[0] == UIMessage(
        id=chat_conversation.messages[0].id,
        createdAt=timezone.now(),
        content="What is in this document?",
        role="user",
        parts=[
            TextUIPart(type="text", text="What is in this document?"),
            FileUIPart(
                type="file", filename="sample.pdf", mediaType="application/pdf", url=document_url
            ),
        ],
    )

    assert chat_conversation.messages[1].id == IsUUID(4)
    assert chat_conversation.messages[1] == UIMessage(
        id=chat_conversation.messages[1].id,
        createdAt=timezone.now(),
        content="This is a document about a single pixel.",
        role="assistant",
        parts=[
            TextUIPart(type="text", text="This is a document about a single pixel."),
        ],
    )

    assert chat_conversation.messages[2].id == IsUUID(4)
    assert chat_conversation.messages[2] == UIMessage(
        id=chat_conversation.messages[2].id,
        createdAt=timezone.now(),
        content="Give more details about this document.",
        role="user",
        parts=[
            TextUIPart(type="text", text="Give more details about this document."),
        ],
    )

    assert chat_conversation.messages[3].id == IsUUID(4)
    assert chat_conversation.messages[3] == UIMessage(
        id=chat_conversation.messages[3].id,
        createdAt=timezone.now(),
        content="This is a document of square, very small and nice.",
        role="assistant",
        parts=[
            TextUIPart(type="text", text="This is a document of square, very small and nice."),
        ],
    )

    _run_id = chat_conversation.pydantic_messages[2]["run_id"]
    assert chat_conversation.pydantic_messages == [
        {
            "instructions": "",
            "kind": "request",
            "parts": [
                {
                    "content": [
                        "What is in this document?",
                        {
                            "force_download": False,
                            "identifier": "sample.pdf",
                            "kind": "document-url",
                            "media_type": "application/pdf",
                            "url": document_url,
                            "vendor_metadata": None,
                        },
                    ],
                    "part_kind": "user-prompt",
                    "timestamp": "2025-10-18T20:48:20.286204Z",
                },
            ],
            # no run_id here
        },
        {
            "finish_reason": None,
            "kind": "response",
            "model_name": "function::agent_model",
            "parts": [
                {
                    "content": "This is a document about a single pixel.",
                    "id": None,
                    "part_kind": "text",
                    "citations": None,
                }
            ],
            "provider_details": None,
            "provider_name": None,
            "provider_response_id": None,
            "timestamp": "2025-10-18T20:48:20.286204Z",
            "usage": {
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
                "output_tokens": 9,
            },
            # no run_id here
        },
        {
            "conversation_id": ANY,
            "instructions": expected_instructions,
            "metadata": None,
            "kind": "request",
            "parts": [
                {
                    "content": ["Give more details about this document."],
                    "part_kind": "user-prompt",
                    "timestamp": "2025-10-18T20:48:20.286204Z",
                }
            ],
            "run_id": _run_id,
            "state": "complete",
            "timestamp": "2025-10-18T20:48:20.286204Z",
        },
        {
            "conversation_id": ANY,
            "finish_reason": None,
            "kind": "response",
            "metadata": None,
            "model_name": "function::agent_model",
            "parts": [
                {
                    "content": "This is a document of square, very small and nice.",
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
            "timestamp": "2025-10-18T20:48:20.286204Z",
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
                "output_tokens": 11,
            },
            "run_id": _run_id,
            "workspace_ref": None,
            "model_id": "function:function::agent_model",
            "canonical_system": None,
            "history_digest": None,
            "failed_attempts": None,
            "pricing_provider": None,
            "request_timestamp": "2025-10-18T20:48:20.286204Z",
            "duration": "PT0S",
        },
    ]


@respx.mock
@freeze_time()
@pytest.mark.parametrize(
    "file_name,content_type",
    [
        ("sample.txt", "text/plain"),
        ("image.md", "text/markdown"),
        # CSV skips document parsing: see test_conversation_with_spreadsheet.py
    ],
)
def test_post_conversation_with_local_not_pdf_document_url(
    # pylint: disable=too-many-arguments,too-many-positional-arguments
    api_client,
    mock_ai_agent_service,
    today_prompt_date,
    file_name,
    content_type,
):
    """
    Test POST to /api/v1/chats/{pk}/conversation/ with a document URL.
    """
    respx.post("https://albert.api.etalab.gouv.fr/v1/collections").mock(
        return_value=httpx.Response(200, json={"id": 123, "object": "collection"})
    )
    respx.post("https://albert.api.etalab.gouv.fr/v1/ocr").mock(
        return_value=httpx.Response(200, json={"pages": [{"markdown": "document content"}]})
    )
    respx.post("https://albert.api.etalab.gouv.fr/v1/documents").mock(
        return_value=httpx.Response(200, json={"id": "document_id", "object": "document"})
    )
    respx.post("https://app-find/api/v1.0/documents/index/").mock(return_value=httpx.Response(200))

    chat_conversation = ChatConversationFactory(owner__language="en-us", collection_id="123")
    api_client.force_authenticate(user=chat_conversation.owner)

    file_path = f"{chat_conversation.pk}/{file_name}"
    ChatConversationAttachmentFactory(  # Must be created by frontend
        conversation=chat_conversation,
        uploaded_by=chat_conversation.owner,
        key=file_path,
        file_name=file_name,
        content_type=content_type,
        upload_state=AttachmentStatus.READY,
    )
    default_storage.save(f"{chat_conversation.pk}/{file_name}", BytesIO(b"Just some text content."))
    document_url = f"/media-key/{chat_conversation.pk}/{file_name}"

    message = UIMessage(
        id="1",
        role="user",
        content="What is in this document?",
        parts=[
            TextUIPart(
                text="What is in this document?",
                type="text",
            ),
            FileUIPart(type="file", filename=file_name, mediaType=content_type, url=document_url),
        ],
    )

    async def agent_model(messages: list[ModelMessage], _info: AgentInfo):
        timestamp_now = timezone.now()

        assert len(messages) == 1
        assert messages[0] == ModelRequest(
            parts=[
                UserPromptPart(
                    content=[
                        "What is in this document?",
                        # No presigned URL for non-PDF documents (not supporter by LLM)
                    ],
                    timestamp=timestamp_now,
                ),
            ],
            timestamp=timestamp_now,
            instructions=messages[0].instructions,
            run_id=messages[0].run_id,
            conversation_id=messages[0].conversation_id,
        )
        _assert_document_instructions(messages[0].instructions, today_prompt_date, file_name)
        yield "This is a document about you."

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
        'data: {"type":"tool-input-available","toolCallId":"XXX","toolName":"document_parsing"'
        f',"input":{{"documents":[{{"identifier":"{file_name}"}}]}}}}\n\n'
        'data: {"type":"tool-output-available","toolCallId":"XXX","output":{"state":"done"}}\n\n'
        'data: {"type":"text-start","id":"0"}\n\n'
        'data: {"type":"text-delta","id":"0","delta":"This is a document about you."}\n\n'
        'data: {"type":"text-end","id":"0"}\n\n'
        'data: {"type":"finish","messageMetadata":{"usage":{"promptTokens":50,"completionTokens":7'
        ',"co2Impact":0.0}}}\n\n'
        "data: [DONE]\n\n"
    )

    # Check that the conversation was updated
    chat_conversation.refresh_from_db()
    assert len(chat_conversation.messages) == 2

    assert chat_conversation.messages[0].id == IsUUID(4)
    assert chat_conversation.messages[0] == UIMessage(
        id=chat_conversation.messages[0].id,
        createdAt=timezone.now(),
        content="What is in this document?",
        experimental_attachments=None,  # We should fix this, but for now document appears in source
        role="user",
        parts=[
            TextUIPart(type="text", text="What is in this document?"),
        ],
    )

    assert chat_conversation.messages[1].id == IsUUID(4)
    assert chat_conversation.messages[1] == UIMessage(
        id=chat_conversation.messages[1].id,
        createdAt=timezone.now(),
        content="This is a document about you.",
        role="assistant",
        parts=[
            TextUIPart(type="text", text="This is a document about you."),
        ],
    )

    timestamp = timezone.now().strftime("%Y-%m-%dT%H:%M:%S.%fZ")
    _formatted_date = formats.date_format(timezone.now(), "l d/m/Y", use_l10n=False)

    _run_id = chat_conversation.pydantic_messages[0]["run_id"]
    instruction_0 = chat_conversation.pydantic_messages[0]["instructions"]
    _assert_document_instructions(instruction_0, today_prompt_date, file_name)
    assert chat_conversation.pydantic_messages == [
        {
            "conversation_id": ANY,
            "instructions": instruction_0,
            "kind": "request",
            "metadata": None,
            "parts": [
                {
                    "content": [
                        "What is in this document?",
                    ],
                    "part_kind": "user-prompt",
                    "timestamp": timestamp,
                },
            ],
            "run_id": _run_id,
            "state": "complete",
            "timestamp": timestamp,
        },
        {
            "conversation_id": ANY,
            "finish_reason": None,
            "kind": "response",
            "metadata": None,
            "model_name": "function::agent_model",
            "parts": [
                {
                    "content": "This is a document about you.",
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
            "timestamp": timestamp,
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
                "output_tokens": 7,
            },
            "run_id": _run_id,
            "workspace_ref": None,
            "model_id": "function:function::agent_model",
            "canonical_system": None,
            "history_digest": None,
            "failed_attempts": None,
            "pricing_provider": None,
            "request_timestamp": timestamp,
            "duration": "PT0S",
        },
    ]
