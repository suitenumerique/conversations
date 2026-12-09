"""A conversation keeps working once it holds more images than the provider takes.

Albert rejects any request carrying more than 8 images with HTTP 400 "Total
number of images exceeds the maximum allowed of 8.", and every image of the
conversation is sent again on each turn (#1027).
"""

# pylint: disable=protected-access
import pytest
from asgiref.sync import sync_to_async
from pydantic_ai import ImageUrl
from pydantic_ai.exceptions import ModelHTTPError
from pydantic_ai.messages import (
    ModelMessage,
    ModelMessagesTypeAdapter,
    ModelRequest,
    ModelResponse,
    TextPart,
    ToolCallPart,
    UserPromptPart,
)
from pydantic_ai.models.function import AgentInfo, DeltaToolCall, FunctionModel

from chat.ai_sdk_types import FileUIPart, TextUIPart, UIMessage
from chat.clients.pydantic_ai import AIAgentService
from chat.factories import ChatConversationFactory
from chat.llm_configuration import LLModel, LLMProvider

pytestmark = pytest.mark.django_db(transaction=True)

PROVIDER_MAX_IMAGES = 8
TOO_MANY_IMAGES_BODY = {"detail": "Total number of images exceeds the maximum allowed of 8."}


def _llm_configuration(max_images_per_request):
    return {
        "default-model": LLModel(
            hrid="default-model",
            model_name="vision-llm",
            human_readable_name="Vision LLM",
            is_active=True,
            icon=None,
            system_prompt="You are an amazing assistant.",
            tools=[],
            supports_image=True,
            max_token_context=200_000,
            max_images_per_request=max_images_per_request,
            provider=LLMProvider(hrid="unused", base_url="https://example.com", api_key="key"),
        ),
    }


def _count_images(messages: list[ModelMessage]) -> int:
    return sum(
        1
        for message in messages
        if isinstance(message, ModelRequest)
        for part in message.parts
        if isinstance(part, UserPromptPart) and isinstance(part.content, list)
        for item in part.content
        if isinstance(item, ImageUrl)
    )


def _question(index: int, with_image: bool) -> UIMessage:
    parts = [TextUIPart(type="text", text=f"Question {index}")]
    if with_image:
        parts.append(
            FileUIPart(
                type="file",
                filename=f"img{index}.png",
                mediaType="image/png",
                url=f"https://example.com/img{index}.png",
            )
        )
    return UIMessage(id=f"q-{index}", role="user", content=f"Question {index}", parts=parts)


class AlbertLikeModel:
    """Answers "ok", or fails the way Albert does past its image limit."""

    def __init__(self):
        self.images_sent: list[int] = []

    async def stream(self, messages: list[ModelMessage], _info: AgentInfo):
        """Count the images of the request, then answer or reject it."""
        count = _count_images(messages)
        self.images_sent.append(count)
        if count > PROVIDER_MAX_IMAGES:
            raise ModelHTTPError(
                status_code=400, model_name="mistral-medium-3-5", body=TOO_MANY_IMAGES_BODY
            )
        yield "ok"


async def _run_turn(conversation, owner, model: AlbertLikeModel, question: UIMessage) -> list:
    service = AIAgentService(conversation, user=owner)
    service.conversation_agent._model = FunctionModel(stream_function=model.stream)
    chunks = [chunk async for chunk in service.stream_data_async([question])]
    await sync_to_async(conversation.refresh_from_db)()
    return chunks


def _stored_images(conversation) -> int:
    history = ModelMessagesTypeAdapter.validate_python(conversation.pydantic_messages)
    return _count_images(history)


@pytest.mark.asyncio
async def test_image_turns_past_the_model_limit_keep_working(settings):
    """Each request stays within the limit, and the history keeps every image."""
    settings.LLM_CONFIGURATIONS = _llm_configuration(max_images_per_request=PROVIDER_MAX_IMAGES)
    conversation = await sync_to_async(ChatConversationFactory)()
    owner = conversation.owner
    model = AlbertLikeModel()

    for index in range(1, 11):
        await _run_turn(conversation, owner, model, _question(index, with_image=True))
    await _run_turn(conversation, owner, model, _question(11, with_image=False))

    assert model.images_sent == [1, 2, 3, 4, 5, 6, 7, 8, 8, 8, 8]
    assert _stored_images(conversation) == 10
    assert len(conversation.messages) == 22


@pytest.mark.asyncio
async def test_a_conversation_already_holding_too_many_images_answers_again(settings):
    """A conversation broken before the limit existed gets an answer again."""
    settings.LLM_CONFIGURATIONS = _llm_configuration(max_images_per_request=PROVIDER_MAX_IMAGES)
    history = []
    for index in range(9):
        history += [
            ModelRequest(
                parts=[
                    UserPromptPart(
                        content=[f"Question {index}", ImageUrl(url=f"https://example.com/{index}")]
                    )
                ]
            ),
            ModelResponse(parts=[TextPart(content="ok")]),
        ]
    conversation = await sync_to_async(ChatConversationFactory)(
        pydantic_messages=ModelMessagesTypeAdapter.dump_python(history, mode="json"),
    )
    owner = conversation.owner
    model = AlbertLikeModel()

    await _run_turn(conversation, owner, model, _question(99, with_image=False))

    assert model.images_sent == [PROVIDER_MAX_IMAGES]
    assert conversation.messages[-1].parts[-1].text == "ok"


@pytest.mark.asyncio
async def test_a_request_rejected_for_too_many_images_does_not_break_the_conversation(settings):
    """With no limit configured, the provider's rejection ends that turn only.

    The turn reports a typed error, and the question is stored without the
    images the provider refused, so the next turn is not sent them again.
    """
    settings.LLM_CONFIGURATIONS = _llm_configuration(max_images_per_request=None)
    conversation = await sync_to_async(ChatConversationFactory)()
    owner = conversation.owner
    model = AlbertLikeModel()

    for index in range(1, 9):
        await _run_turn(conversation, owner, model, _question(index, with_image=True))
    rejected = await _run_turn(conversation, owner, model, _question(9, with_image=True))

    assert any('"errorText":"model_too_many_images"' in chunk for chunk in rejected)
    assert await sync_to_async(conversation.stream_chunks.count)() == 0
    assert _stored_images(conversation) == PROVIDER_MAX_IMAGES
    question = conversation.messages[-1]
    assert question.role == "user"
    assert [part.type for part in question.parts] == ["text"]

    await _run_turn(conversation, owner, model, _question(10, with_image=False))

    assert model.images_sent[-2:] == [PROVIDER_MAX_IMAGES + 1, PROVIDER_MAX_IMAGES]
    assert conversation.messages[-1].parts[-1].text == "ok"


@pytest.mark.asyncio
async def test_a_refusal_after_a_tool_step_keeps_the_step(settings):
    """A request refused after a tool call stores the step, without the images."""
    settings.LLM_CONFIGURATIONS = _llm_configuration(max_images_per_request=None)
    settings.AI_AGENT_TOOLS = ["get_current_weather"]
    conversation = await sync_to_async(ChatConversationFactory)()
    owner = conversation.owner
    calls = []

    async def tool_then_refusal(_messages: list[ModelMessage], info: AgentInfo):
        calls.append(1)
        if len(calls) == 1:
            yield {
                0: DeltaToolCall(
                    name=info.function_tools[0].name,
                    json_args='{"location": "Paris", "unit": "celsius"}',
                    tool_call_id="call-1",
                )
            }
            return
        raise ModelHTTPError(
            status_code=400, model_name="mistral-medium-3-5", body=TOO_MANY_IMAGES_BODY
        )

    service = AIAgentService(conversation, user=owner)
    service.conversation_agent._model = FunctionModel(stream_function=tool_then_refusal)
    chunks = [chunk async for chunk in service.stream_data_async([_question(1, with_image=True)])]
    await sync_to_async(conversation.refresh_from_db)()

    assert any('"errorText":"model_too_many_images"' in chunk for chunk in chunks)
    history = ModelMessagesTypeAdapter.validate_python(conversation.pydantic_messages)
    assert any(
        isinstance(part, ToolCallPart)
        for message in history
        if isinstance(message, ModelResponse)
        for part in message.parts
    )
    assert _count_images(history) == 0
