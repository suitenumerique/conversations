"""Unit tests for chat conversation actions with image URL."""

import uuid
from unittest.mock import ANY

from django.core.files.base import ContentFile
from django.core.files.storage import default_storage
from django.utils import formats, timezone

import pytest
from dirty_equals import IsUUID
from freezegun import freeze_time
from pydantic_ai import ModelRequest, RequestUsage
from pydantic_ai.messages import (
    ImageUrl,
    ModelMessage,
    ModelResponse,
    TextPart,
    UserPromptPart,
)
from pydantic_ai.models.function import AgentInfo, FunctionModel
from rest_framework import status

from core.file_upload.enums import FileToLLMMode

from chat.agents.conversation import PREVENT_URL_HALLUCINATION_INSTRUCTION
from chat.ai_sdk_types import (
    FileUIPart,
    TextUIPart,
    UIMessage,
)
from chat.factories import ChatConversationAttachmentFactory, ChatConversationFactory
from chat.tests.utils import replace_uuids_with_placeholder
from chat.tools.descriptions import (
    CALCULATE_SYSTEM_PROMPT,
    SELF_DOCUMENTATION_SYSTEM_PROMPT,
    WEB_SEARCH_UNAVAILABLE_PROMPT,
)

# enable database transactions for tests:
# transaction=True ensures that the data are available in the database
# in other threads
pytestmark = pytest.mark.django_db(transaction=True)


@pytest.fixture(autouse=True)
def ai_settings(settings):
    """Fixture to set AI service URLs for testing."""
    settings.AI_AGENT_INSTRUCTIONS = "You are a helpful test assistant :)"
    return settings


@pytest.fixture(name="sample_image_content")
def fixture_sample_image_content():
    """Create a dummy image content as bytes."""
    # This is a simple, valid 1x1 PNG image content.
    return (
        b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00\x00\x01\x00\x00\x00\x01"
        b"\x08\x06\x00\x00\x00\x1f\x15\xc4\x89\x00\x00\x00\x0cIDATx\x9c\x63\x00"
        b"\x01\x00\x00\x05\x00\x01\r\n-\xb4\x00\x00\x00\x00IEND\xaeB`\x82"
    )


@freeze_time("2025-10-18T20:48:20.286204Z")
def test_post_conversation_with_local_image_url(
    api_client,
    mock_ai_agent_service,
):
    """
    Test POST to /api/v1/chats/{pk}/conversation/ with an image URL.
    """
    chat_conversation = ChatConversationFactory(owner__language="en-us")
    api_client.force_authenticate(user=chat_conversation.owner)
    ChatConversationAttachmentFactory(  # Must be created by frontend
        conversation=chat_conversation,
        uploaded_by=chat_conversation.owner,
        key=f"{chat_conversation.pk}/sample.png",
    )

    image_url = f"/media-key/{chat_conversation.pk}/sample.png"

    message = UIMessage(
        id="1",
        role="user",
        content="What is in this image?",
        parts=[
            TextUIPart(
                text="What is in this image?",
                type="text",
            ),
            FileUIPart(type="file", filename="sample.png", mediaType="image/png", url=image_url),
        ],
    )

    async def agent_model(messages: list[ModelMessage], _info: AgentInfo):
        presigned_url = messages[0].parts[0].content[1].url
        # assert presigned_url.startswith("http://localhost:9000/conversations-media-storage/")
        assert presigned_url.find("X-Amz-Signature=") != -1
        assert presigned_url.find("X-Amz-Date=") != -1
        assert presigned_url.find("X-Amz-Expires=") != -1
        formatted_date = formats.date_format(timezone.now(), "l d/m/Y", use_l10n=False)

        assert messages == [
            ModelRequest(
                parts=[
                    UserPromptPart(
                        content=[
                            "What is in this image?",
                            ImageUrl(
                                url=presigned_url,  # presigned URL for this conversation
                                media_type="image/png",
                                identifier="sample.png",
                            ),
                        ],
                        timestamp=timezone.now(),
                    ),
                ],
                instructions="You are a helpful test assistant :)\n\nToday is "
                f"{formatted_date}.\n\nAnswer in english."
                f"\n\n{PREVENT_URL_HALLUCINATION_INSTRUCTION}"
                f"\n\n{SELF_DOCUMENTATION_SYSTEM_PROMPT}"
                f"\n\n{CALCULATE_SYSTEM_PROMPT}"
                f"\n\n{WEB_SEARCH_UNAVAILABLE_PROMPT}",
                run_id=messages[0].run_id,
                conversation_id=messages[0].conversation_id,
                timestamp=timezone.now(),
            )
        ]
        yield "This is an image of a single pixel."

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
        'data: {"type":"text-delta","id":"0","delta":"This is an image of a single pixel."}\n'
        "\n"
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
        id=chat_conversation.messages[0].id,  # don't test the value directly
        createdAt=timezone.now(),
        content="What is in this image?",
        role="user",
        parts=[
            TextUIPart(type="text", text="What is in this image?"),
            FileUIPart(type="file", filename="sample.png", mediaType="image/png", url=image_url),
        ],
    )

    assert chat_conversation.messages[1].id == IsUUID(4)
    assert chat_conversation.messages[1] == UIMessage(
        id=chat_conversation.messages[1].id,  # don't test the value directly
        createdAt=timezone.now(),
        content="This is an image of a single pixel.",
        role="assistant",
        parts=[
            TextUIPart(type="text", text="This is an image of a single pixel."),
        ],
    )

    _run_id = chat_conversation.pydantic_messages[0]["run_id"]
    assert chat_conversation.pydantic_messages == [
        {
            "conversation_id": ANY,
            "instructions": (
                "You are a helpful test assistant :)\n\nToday is Saturday 18/10/2025."
                "\n\nAnswer in english."
                f"\n\n{PREVENT_URL_HALLUCINATION_INSTRUCTION}"
                f"\n\n{SELF_DOCUMENTATION_SYSTEM_PROMPT}"
                f"\n\n{CALCULATE_SYSTEM_PROMPT}"
                f"\n\n{WEB_SEARCH_UNAVAILABLE_PROMPT}"
            ),
            "kind": "request",
            "metadata": None,
            "parts": [
                {
                    "content": [
                        "What is in this image?",
                        {
                            "force_download": False,
                            "identifier": "sample.png",
                            "kind": "image-url",
                            "media_type": "image/png",
                            "url": image_url,
                            "vendor_metadata": None,
                        },
                    ],
                    "part_kind": "user-prompt",
                    "timestamp": "2025-10-18T20:48:20.286204Z",
                },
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
                    "content": "This is an image of a single pixel.",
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
                "output_tokens": 9,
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


@freeze_time()
def test_post_conversation_with_local_image_wrong_url(
    api_client,
    today_prompt_date,
    mock_ai_agent_service,
):
    """
    Test POST to /api/v1/chats/{pk}/conversation/ with a tampered URL.
    """
    chat_conversation = ChatConversationFactory(owner__language="en-us")
    api_client.force_authenticate(user=chat_conversation.owner)

    image_url = f"/media-key/{uuid.uuid4()}/sample.png"

    message = UIMessage(
        id="1",
        role="user",
        content="What is in this image?",
        parts=[
            TextUIPart(
                text="What is in this image?",
                type="text",
            ),
            FileUIPart(type="file", filename="sample.png", mediaType="image/png", url=image_url),
        ],
    )

    async def agent_model(messages: list[ModelMessage], _info: AgentInfo):
        assert messages == [
            ModelRequest(
                parts=[
                    UserPromptPart(
                        content=[
                            "What is in this image?",
                            ImageUrl(
                                url=image_url,  # not presigned URL for this conversation
                                media_type="image/png",
                                identifier="sample.png",
                            ),
                        ],
                        timestamp=timezone.now(),
                    ),
                ],
                timestamp=timezone.now(),
                instructions=(
                    f"You are a helpful test assistant :)\n\n{today_prompt_date}"
                    "\n\nAnswer in english."
                    f"\n\n{PREVENT_URL_HALLUCINATION_INSTRUCTION}"
                    f"\n\n{SELF_DOCUMENTATION_SYSTEM_PROMPT}"
                    f"\n\n{CALCULATE_SYSTEM_PROMPT}"
                    f"\n\n{WEB_SEARCH_UNAVAILABLE_PROMPT}"
                ),
                run_id=messages[0].run_id,
                conversation_id=messages[0].conversation_id,
            )
        ]
        yield "cannot read image."  # IRL a 400 error would be raised by the LLM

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
        'data: {"type":"text-delta","id":"0","delta":"cannot read image."}\n\n'
        'data: {"type":"text-end","id":"0"}\n\n'
        'data: {"type":"finish","messageMetadata":{"usage":{"promptTokens":50,"completionToke'
        'ns":4,"co2Impact":0.0}}}\n\n'
        "data: [DONE]\n\n"
    )

    # We don't check conversation messages here because the LLM would
    # normally raise an error when trying to access the image.


def test_post_conversation_never_reads_an_image_of_another_conversation(
    api_client, mock_ai_agent_service, settings
):
    """
    A URL climbing out of the conversation with `..` never resolves to the other
    user's file, neither in the new message nor when replayed from the history.
    """
    settings.FILE_TO_LLM_MODE = FileToLLMMode.BACKEND_BASE64
    chat_conversation = ChatConversationFactory()
    api_client.force_authenticate(user=chat_conversation.owner)
    victim = ChatConversationAttachmentFactory(file_name="secret.png")
    default_storage.save(victim.key, ContentFile(b"secret image"))

    traversal_url = f"/media-key/{chat_conversation.pk}/../{victim.key}"
    turns = [
        [
            TextUIPart(text="What is in this image?", type="text"),
            FileUIPart(
                type="file", filename="secret.png", mediaType="image/png", url=traversal_url
            ),
        ],
        [TextUIPart(text="Describe it again.", type="text")],
    ]
    received_urls = []

    async def agent_model(messages: list[ModelMessage], _info: AgentInfo):
        received_urls.append(
            [
                content.url
                for message in messages
                for part in message.parts
                if isinstance(part, UserPromptPart) and not isinstance(part.content, str)
                for content in part.content
                if isinstance(content, ImageUrl)
            ]
        )
        yield "cannot read image."

    try:
        for index, parts in enumerate(turns, start=1):
            message = UIMessage(id=str(index), role="user", parts=parts)
            with mock_ai_agent_service(FunctionModel(stream_function=agent_model)):
                response = api_client.post(
                    f"/api/v1.0/chats/{chat_conversation.pk}/conversation/",
                    data={"message": message.model_dump(mode="json")},
                    format="json",
                )
                assert response.status_code == status.HTTP_200_OK
                b"".join(response.streaming_content)  # the turn only runs as it is read
    finally:
        default_storage.delete(victim.key)

    # Unresolved both times: a resolved image would be a `data:` URL.
    assert received_urls == [[traversal_url], [traversal_url]]


@freeze_time()
def test_post_conversation_with_remote_image_url(
    api_client,
    today_prompt_date,
    mock_ai_agent_service,
):
    """
    Test POST to /api/v1/chats/{pk}/conversation/ with a remote URL.
    """
    chat_conversation = ChatConversationFactory(owner__language="en-us")
    api_client.force_authenticate(user=chat_conversation.owner)

    image_url = "https://example.com/sample.png"

    message = UIMessage(
        id="1",
        role="user",
        content="What is in this image?",
        parts=[
            TextUIPart(
                text="What is in this image?",
                type="text",
            ),
            FileUIPart(type="file", filename="sample.png", mediaType="image/png", url=image_url),
        ],
    )

    async def agent_model(messages: list[ModelMessage], _info: AgentInfo):
        assert messages == [
            ModelRequest(
                parts=[
                    UserPromptPart(
                        content=[
                            "What is in this image?",
                            ImageUrl(
                                url=image_url,  # remote URL
                                media_type="image/png",
                                identifier="sample.png",
                            ),
                        ],
                        timestamp=timezone.now(),
                    ),
                ],
                instructions=(
                    "You are a helpful test assistant :)\n\n"
                    f"{today_prompt_date}\n\nAnswer in english."
                    f"\n\n{PREVENT_URL_HALLUCINATION_INSTRUCTION}"
                    f"\n\n{SELF_DOCUMENTATION_SYSTEM_PROMPT}"
                    f"\n\n{CALCULATE_SYSTEM_PROMPT}"
                    f"\n\n{WEB_SEARCH_UNAVAILABLE_PROMPT}"
                ),
                run_id=messages[0].run_id,
                conversation_id=messages[0].conversation_id,
                timestamp=timezone.now(),
            )
        ]
        yield "This is an image of a single pixel."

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
        'data: {"type":"text-delta","id":"0","delta":"This is an image of a single pixel."}\n'
        "\n"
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
        id=chat_conversation.messages[0].id,  # don't test the value directly
        createdAt=timezone.now(),
        content="What is in this image?",
        role="user",
        parts=[
            TextUIPart(type="text", text="What is in this image?"),
            FileUIPart(type="file", filename="sample.png", mediaType="image/png", url=image_url),
        ],
    )

    assert chat_conversation.messages[1].id == IsUUID(4)
    assert chat_conversation.messages[1] == UIMessage(
        id=chat_conversation.messages[1].id,  # don't test the value directly
        createdAt=timezone.now(),
        content="This is an image of a single pixel.",
        role="assistant",
        parts=[
            TextUIPart(type="text", text="This is an image of a single pixel."),
        ],
    )


@freeze_time("2025-10-18T20:48:20.286204Z")
def test_post_conversation_with_local_image_url_in_history(
    api_client,
    today_prompt_date,
    mock_ai_agent_service,
):
    """
    Test POST to /api/v1/chats/{pk}/conversation/ with an image URL.
    """
    chat_conversation_pk = "0be55da5-8eb7-4dad-aa0f-fea454bd5809"
    image_url = f"/media-key/{chat_conversation_pk}/sample.png"
    chat_conversation = ChatConversationFactory(
        pk=chat_conversation_pk,
        owner__language="en-us",
        messages=[
            UIMessage(
                id=str(uuid.uuid4()),
                createdAt=timezone.now(),
                content="What is in this image?",
                role="user",
                parts=[
                    TextUIPart(type="text", text="What is in this image?"),
                    FileUIPart(
                        type="file", filename="sample.png", mediaType="image/png", url=image_url
                    ),
                ],
            ),
            UIMessage(
                id=str(uuid.uuid4()),
                createdAt=timezone.now(),
                content="This is an image of a single pixel.",
                role="assistant",
                parts=[
                    TextUIPart(type="text", text="This is an image of a single pixel."),
                ],
            ),
        ],
        pydantic_messages=[
            {
                "instructions": (
                    "You are a helpful test assistant :)\n\n"
                    f"{today_prompt_date}\n\nAnswer in english."
                    f"\n\n{PREVENT_URL_HALLUCINATION_INSTRUCTION}"
                    f"\n\n{SELF_DOCUMENTATION_SYSTEM_PROMPT}"
                    f"\n\n{CALCULATE_SYSTEM_PROMPT}"
                    f"\n\n{WEB_SEARCH_UNAVAILABLE_PROMPT}"
                ),
                "kind": "request",
                "parts": [
                    {
                        "content": [
                            "What is in this image?",
                            {
                                "force_download": False,
                                "identifier": "sample.png",
                                "kind": "image-url",
                                "media_type": "image/png",
                                "url": image_url,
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
                        "content": "This is an image of a single pixel.",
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
        key=f"{chat_conversation.pk}/sample.png",
    )

    image_url = f"/media-key/{chat_conversation.pk}/sample.png"

    message = UIMessage(
        id="3",
        role="user",
        content="Give more details about this image.",
        parts=[
            TextUIPart(
                text="Give more details about this image.",
                type="text",
            ),
        ],
    )

    async def agent_model(messages: list[ModelMessage], _info: AgentInfo):
        presigned_url = messages[0].parts[0].content[1].url
        assert presigned_url.startswith("http://localhost:9000/conversations-media-storage/")
        assert presigned_url.find("X-Amz-Signature=") != -1
        assert presigned_url.find("X-Amz-Date=") != -1
        assert presigned_url.find("X-Amz-Expires=") != -1

        timestamp_now = timezone.now()

        assert messages == [
            ModelRequest(
                parts=[
                    UserPromptPart(
                        content=[
                            "What is in this image?",
                            ImageUrl(
                                url=presigned_url,  # presigned URL in history
                                media_type="image/png",
                                identifier="sample.png",
                            ),
                        ],
                        timestamp=timestamp_now,
                    ),
                ],
                instructions=(
                    "You are a helpful test assistant :)\n\n"
                    f"{today_prompt_date}\n\nAnswer in english."
                    f"\n\n{PREVENT_URL_HALLUCINATION_INSTRUCTION}"
                    f"\n\n{SELF_DOCUMENTATION_SYSTEM_PROMPT}"
                    f"\n\n{CALCULATE_SYSTEM_PROMPT}"
                    f"\n\n{WEB_SEARCH_UNAVAILABLE_PROMPT}"
                ),
            ),
            ModelResponse(
                parts=[TextPart(content="This is an image of a single pixel.")],
                usage=RequestUsage(input_tokens=50, output_tokens=9),
                model_name="function::agent_model",
                timestamp=timezone.now(),
            ),
            ModelRequest(
                parts=[
                    UserPromptPart(
                        content=[
                            "Give more details about this image.",
                        ],
                        timestamp=timestamp_now,
                    )
                ],
                run_id=messages[2].run_id,
                conversation_id=messages[2].conversation_id,
                instructions="You are a helpful test assistant :)\n\n"
                "Today is Saturday 18/10/2025.\n\nAnswer in english."
                f"\n\n{PREVENT_URL_HALLUCINATION_INSTRUCTION}"
                f"\n\n{SELF_DOCUMENTATION_SYSTEM_PROMPT}"
                f"\n\n{CALCULATE_SYSTEM_PROMPT}"
                f"\n\n{WEB_SEARCH_UNAVAILABLE_PROMPT}",
                timestamp=timestamp_now,
            ),
        ]
        yield "This is an image of square, very small and nice."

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
        'data: {"type":"text-delta","id":"0","delta":"This is an image of square, very small '
        'and nice."}\n\n'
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
        id=chat_conversation.messages[0].id,  # don't test the value directly
        createdAt=timezone.now(),
        content="What is in this image?",
        role="user",
        parts=[
            TextUIPart(type="text", text="What is in this image?"),
            FileUIPart(type="file", filename="sample.png", mediaType="image/png", url=image_url),
        ],
    )

    assert chat_conversation.messages[1].id == IsUUID(4)
    assert chat_conversation.messages[1] == UIMessage(
        id=chat_conversation.messages[1].id,  # don't test the value directly
        createdAt=timezone.now(),
        content="This is an image of a single pixel.",
        role="assistant",
        parts=[
            TextUIPart(type="text", text="This is an image of a single pixel."),
        ],
    )

    assert chat_conversation.messages[2].id == IsUUID(4)
    assert chat_conversation.messages[2] == UIMessage(
        id=chat_conversation.messages[2].id,  # don't test the value directly
        createdAt=timezone.now(),
        content="Give more details about this image.",
        role="user",
        parts=[
            TextUIPart(type="text", text="Give more details about this image."),
        ],
    )

    assert chat_conversation.messages[3].id == IsUUID(4)
    assert chat_conversation.messages[3] == UIMessage(
        id=chat_conversation.messages[3].id,  # don't test the value directly
        createdAt=timezone.now(),
        content="This is an image of square, very small and nice.",
        role="assistant",
        parts=[
            TextUIPart(type="text", text="This is an image of square, very small and nice."),
        ],
    )

    _run_id = chat_conversation.pydantic_messages[2]["run_id"]
    assert chat_conversation.pydantic_messages == [
        {
            "instructions": f"You are a helpful test assistant :)\n\n{today_prompt_date}"
            "\n\nAnswer in english."
            f"\n\n{PREVENT_URL_HALLUCINATION_INSTRUCTION}"
            f"\n\n{SELF_DOCUMENTATION_SYSTEM_PROMPT}"
            f"\n\n{CALCULATE_SYSTEM_PROMPT}"
            f"\n\n{WEB_SEARCH_UNAVAILABLE_PROMPT}",
            "kind": "request",
            "parts": [
                {
                    "content": [
                        "What is in this image?",
                        {
                            "force_download": False,
                            "identifier": "sample.png",
                            "kind": "image-url",
                            "media_type": "image/png",
                            "url": image_url,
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
                    "content": "This is an image of a single pixel.",
                    "citations": None,
                    "id": None,
                    "part_kind": "text",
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
        {
            "conversation_id": ANY,
            "instructions": "You are a helpful test assistant :)\n\nToday is Saturday 18/10/2025."
            "\n\nAnswer in english."
            f"\n\n{PREVENT_URL_HALLUCINATION_INSTRUCTION}"
            f"\n\n{SELF_DOCUMENTATION_SYSTEM_PROMPT}"
            f"\n\n{CALCULATE_SYSTEM_PROMPT}"
            f"\n\n{WEB_SEARCH_UNAVAILABLE_PROMPT}",
            "kind": "request",
            "metadata": None,
            "parts": [
                {
                    "content": ["Give more details about this image."],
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
                    "content": "This is an image of square, very small and nice.",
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
