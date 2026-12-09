"""Conversation endpoint tests for reading pasted La Suite Docs links."""

import asyncio
import json
import uuid
from io import BytesIO
from unittest import mock

from django.core.files.storage import default_storage
from django.db import DatabaseError

import httpx
import pytest
import respx
from botocore.exceptions import ClientError
from pydantic_ai.messages import ModelMessage, ToolReturnPart
from pydantic_ai.models.function import AgentInfo, DeltaToolCall, FunctionModel
from rest_framework import status

from core.feature_flags.flags import FeatureToggle

from chat.ai_sdk_types import TextUIPart, UIMessage
from chat.docs_client import DocsClient, DocsFetchError, DocsFetchFailure
from chat.factories import ChatConversationAttachmentFactory, ChatConversationFactory
from chat.llm_configuration import LLModel, LLMProvider
from chat.models import ChatConversationAttachment

# transaction=True: the turn runs in another thread and must see the test data.
pytestmark = pytest.mark.django_db(transaction=True)

DOCS_BASE_URL = "https://docs.example.com/"
DOCUMENT_ID = uuid.UUID("0b8f1e9a-3c5d-4e2f-9a1b-7c6d5e4f3a21")
OTHER_DOCUMENT_ID = uuid.UUID("5a4b3c2d-1e0f-4a9b-8c7d-6e5f4a3b2c1d")
ALBERT_URL = "https://albert.api.etalab.gouv.fr/v1"


def _formatted_content_url(document_id):
    """Docs external API endpoint returning a document as markdown."""
    return (
        f"{DOCS_BASE_URL}external_api/v1.0/documents/{document_id}/formatted-content/"
        "?content_format=markdown"
    )


def _docs_response(content="# Meeting notes\n\nThe budget is 42 euros.", title="Meeting notes"):
    """A successful formatted-content response."""
    return httpx.Response(
        status.HTTP_200_OK,
        json={
            "id": str(DOCUMENT_ID),
            "title": title,
            "content": content,
            "created_at": "2026-10-01T10:00:00Z",
            "updated_at": "2026-10-02T12:30:00Z",
        },
    )


@pytest.fixture(autouse=True)
def docs_settings(settings, feature_flags):
    """Enable Docs link fetching against a mocked Docs and Albert RAG backend.

    The model has enough context for a small snapshot to be inlined in its instructions.
    """
    settings.DOCS_BASE_URL = DOCS_BASE_URL
    settings.DOCUMENT_CONTEXT_SECURITY_BUFFER_TOKENS = 0
    settings.LLM_CONFIGURATIONS = {
        "default-model": LLModel(
            hrid="default-model",
            model_name="amazing-llm",
            human_readable_name="Amazing LLM",
            is_active=True,
            icon=None,
            system_prompt="You are an amazing assistant.",
            tools=[],
            max_token_context=4000,
            provider=LLMProvider(hrid="unused", base_url="https://example.com", api_key="key"),
        ),
    }
    settings.RAG_DOCUMENT_SEARCH_BACKEND = (
        "chat.agent_rag.document_rag_backends.albert_rag_backend.AlbertRagBackend"
    )
    feature_flags.docs_link_fetching = FeatureToggle.ENABLED
    feature_flags.document_upload = FeatureToggle.ENABLED
    return settings


@pytest.fixture(name="albert_api")
def albert_api_fixture():
    """Mock the Albert collection and document endpoints."""
    respx.post(f"{ALBERT_URL}/collections").mock(
        return_value=httpx.Response(status.HTTP_200_OK, json={"id": "123"})
    )
    respx.post(f"{ALBERT_URL}/documents").mock(
        return_value=httpx.Response(status.HTTP_201_CREATED, json={"id": 456})
    )


@pytest.fixture(name="conversation")
def conversation_fixture(api_client):
    """A conversation whose owner is logged in with an OIDC access token."""
    conversation = ChatConversationFactory(owner__language="en-us")
    api_client.force_login(conversation.owner)
    session = api_client.session
    session["oidc_access_token"] = "test-token"
    session.save()
    return conversation


@pytest.fixture(name="model_instructions")
def model_instructions_fixture(mock_ai_agent_service):
    """Run the turn on a fake model and collect the instructions it receives."""
    received = []

    async def agent_model(_messages: list[ModelMessage], info: AgentInfo):
        received.append(info.instructions)
        yield "Here is my answer."

    with mock_ai_agent_service(FunctionModel(stream_function=agent_model)):
        yield received


def _post_message(api_client, conversation, text):
    """Post a user message and return the fully streamed response body."""
    message = UIMessage(
        id="1", role="user", content=text, parts=[TextUIPart(type="text", text=text)]
    )
    response = api_client.post(
        f"/api/v1.0/chats/{conversation.pk}/conversation/",
        data={"messages": [message.model_dump(mode="json")]},
        format="json",
    )
    assert response.status_code == status.HTTP_200_OK
    return b"".join(response.streaming_content).decode("utf-8")


def _log_line(json_logs, event):
    """The only log line of ``event``."""
    [line] = [line for line in json_logs() if line["event"] == event]
    return line


@respx.mock
def test_docs_link_flag_disabled_does_not_call_docs(
    api_client, conversation, feature_flags, model_instructions
):
    """With the flag off, a pasted Docs link is left untouched."""
    feature_flags.docs_link_fetching = FeatureToggle.DISABLED
    docs_route = respx.get(_formatted_content_url(DOCUMENT_ID)).mock(return_value=_docs_response())

    content = _post_message(
        api_client, conversation, f"Summarize {DOCS_BASE_URL}docs/{DOCUMENT_ID}/"
    )

    assert not docs_route.called
    assert "document_parsing" not in content
    assert model_instructions
    assert not ChatConversationAttachment.objects.filter(conversation=conversation).exists()


@respx.mock
def test_docs_link_success_creates_indexed_snapshot(
    api_client,
    conversation,
    albert_api,  # pylint: disable=unused-argument
    model_instructions,
):
    """A readable Docs link becomes an indexed attachment whose content reaches the model."""
    docs_route = respx.get(_formatted_content_url(DOCUMENT_ID)).mock(return_value=_docs_response())

    content = _post_message(
        api_client, conversation, f"Summarize {DOCS_BASE_URL}docs/{DOCUMENT_ID}/ please"
    )

    assert docs_route.call_count == 1
    assert docs_route.calls[0].request.headers["Authorization"] == "Bearer test-token"
    assert (
        f'"toolName":"document_parsing","input":{{"documents":'
        f'[{{"identifier":"{DOCS_BASE_URL}docs/{DOCUMENT_ID}/"}}]}}'
    ) in content
    assert '"output":{"state":"done"}' in content

    attachment = ChatConversationAttachment.objects.get(conversation=conversation)
    assert attachment.docs_document_id == DOCUMENT_ID
    assert attachment.file_name == "Meeting notes.md"
    assert attachment.content_type == "text/markdown"
    assert attachment.upload_state == "ready"
    assert attachment.uploaded_by == conversation.owner
    assert attachment.key.startswith(f"{conversation.pk}/attachments/")
    assert attachment.rag_document_id == "456"
    assert attachment.is_indexed
    with default_storage.open(attachment.key, "rb") as file:
        assert file.read() == b"# Meeting notes\n\nThe budget is 42 euros."

    assert "The budget is 42 euros." in model_instructions[0]


@respx.mock
def test_docs_link_read_by_rag_is_cited_once(
    api_client,
    conversation,
    albert_api,  # pylint: disable=unused-argument
    mock_ai_agent_service,
):
    """
    A Docs document too large to inline, then searched, is cited once by its Docs URL
    and title, in the turn that links it and in a later one that does not.
    """
    respx.get(_formatted_content_url(DOCUMENT_ID)).mock(
        return_value=_docs_response(content="The budget is 42 euros. " * 2000)
    )
    hit = {
        "method": "semantic",
        "chunk": {
            "id": 1,
            "document_id": 456,
            "content": "The budget is 42 euros.",
            "metadata": {"document_name": "Meeting notes.md"},
        },
        "score": 0.9,
    }
    respx.post(f"{ALBERT_URL}/search").mock(
        return_value=httpx.Response(
            status.HTTP_200_OK,
            json={"data": [hit, hit], "usage": {"prompt_tokens": 1, "completion_tokens": 0}},
        )
    )

    async def agent_model(messages: list[ModelMessage], _info: AgentInfo):
        if any(isinstance(part, ToolReturnPart) for part in messages[-1].parts):
            yield "The budget is 42 euros."
        else:
            yield {0: DeltaToolCall(name="document_search_rag", json_args='{"query": "budget"}')}

    docs_url = f"{DOCS_BASE_URL}docs/{DOCUMENT_ID}/"
    with mock_ai_agent_service(FunctionModel(stream_function=agent_model)):
        for question in (f"What is the budget in {docs_url}", "Check the budget again"):
            content = _post_message(api_client, conversation, question)

            assert content.count('"type":"source-url"') == 1
            assert f'"url":"{docs_url}","title":"Meeting notes"}}' in content
            conversation.refresh_from_db()
            sources = [
                (part.url, part.title)
                for part in conversation.messages[-1].parts
                if part.type == "source-url"
            ]
            assert sources == [(docs_url, "Meeting notes")]


@respx.mock
def test_docs_link_success_tells_model_link_was_read(
    api_client,
    conversation,
    albert_api,  # pylint: disable=unused-argument
    model_instructions,
):
    """The model is told which attached document the pasted link points to."""
    respx.get(_formatted_content_url(DOCUMENT_ID)).mock(return_value=_docs_response())

    _post_message(api_client, conversation, f"Read {DOCS_BASE_URL}docs/{DOCUMENT_ID}/")

    assert (
        f"The Docs document linked at {DOCS_BASE_URL}docs/{DOCUMENT_ID}/ has been read and "
        'attached to this conversation as "Meeting notes.md".'
    ) in model_instructions[0]


@respx.mock
def test_docs_link_repaste_replaces_snapshot(
    api_client,
    conversation,
    albert_api,  # pylint: disable=unused-argument
    model_instructions,
):
    """Pasting a link again deletes the old snapshot (RAG, S3, row) and keeps only the new one."""
    conversation.collection_id = "123"
    conversation.save()
    old_key = f"{conversation.pk}/attachments/{uuid.uuid4()}.md"
    default_storage.save(old_key, BytesIO(b"Old content"))
    old_attachment = ChatConversationAttachmentFactory(
        conversation=conversation,
        uploaded_by=conversation.owner,
        key=old_key,
        file_name="Meeting notes.md",
        content_type="text/markdown",
        upload_state="ready",
        rag_document_id="111",
        is_indexed=True,
        docs_document_id=DOCUMENT_ID,
    )
    rag_delete_route = respx.delete(f"{ALBERT_URL}/documents/111").mock(
        return_value=httpx.Response(status.HTTP_204_NO_CONTENT)
    )
    respx.get(_formatted_content_url(DOCUMENT_ID)).mock(
        return_value=_docs_response(content="The budget is now 50 euros.")
    )

    _post_message(api_client, conversation, f"Again: {DOCS_BASE_URL}docs/{DOCUMENT_ID}/")

    assert rag_delete_route.call_count == 1
    assert not default_storage.exists(old_key)
    assert not ChatConversationAttachment.objects.filter(pk=old_attachment.pk).exists()
    attachment = ChatConversationAttachment.objects.get(
        conversation=conversation, docs_document_id=DOCUMENT_ID
    )
    with default_storage.open(attachment.key, "rb") as file:
        assert file.read() == b"The budget is now 50 euros."
    assert "The budget is now 50 euros." in model_instructions[0]
    assert "Old content" not in model_instructions[0]


@respx.mock
def test_docs_link_repaste_keeps_new_snapshot_when_old_one_cannot_be_deleted(
    api_client,
    conversation,
    albert_api,  # pylint: disable=unused-argument
    model_instructions,
    json_logs,
):
    """A failure to delete the old snapshot row still tells the model the link was read.

    The row is deleted first: when that fails, its file and RAG document are kept.
    """
    conversation.collection_id = "123"
    conversation.save()
    old_key = f"{conversation.pk}/attachments/{uuid.uuid4()}.md"
    default_storage.save(old_key, BytesIO(b"Old content"))
    old_attachment = ChatConversationAttachmentFactory(
        conversation=conversation,
        uploaded_by=conversation.owner,
        key=old_key,
        file_name="Meeting notes.md",
        content_type="text/markdown",
        upload_state="ready",
        rag_document_id="111",
        docs_document_id=DOCUMENT_ID,
    )
    rag_delete_route = respx.delete(f"{ALBERT_URL}/documents/111")
    respx.get(_formatted_content_url(DOCUMENT_ID)).mock(
        return_value=_docs_response(content="The budget is now 50 euros.")
    )

    with mock.patch.object(
        ChatConversationAttachment, "adelete", side_effect=DatabaseError("boom")
    ):
        _post_message(api_client, conversation, f"Again: {DOCS_BASE_URL}docs/{DOCUMENT_ID}/")

    assert _log_line(json_logs, "docs_snapshot_replace_failed")["document_id"] == str(DOCUMENT_ID)
    assert not rag_delete_route.called
    assert default_storage.exists(old_key)
    assert (
        f"The Docs document linked at {DOCS_BASE_URL}docs/{DOCUMENT_ID}/ has been read and "
        'attached to this conversation as "Meeting notes.md".'
    ) in model_instructions[0]
    new_attachment = ChatConversationAttachment.objects.exclude(pk=old_attachment.pk).get(
        conversation=conversation, docs_document_id=DOCUMENT_ID
    )
    assert new_attachment.rag_document_id == "456"


@respx.mock
def test_docs_link_forbidden_does_not_abort_turn(
    api_client, conversation, model_instructions, json_logs
):
    """A 403 from Docs becomes a note for the model and the turn still answers."""
    respx.get(_formatted_content_url(DOCUMENT_ID)).mock(
        return_value=httpx.Response(status.HTTP_403_FORBIDDEN)
    )

    content = _post_message(api_client, conversation, f"Read {DOCS_BASE_URL}docs/{DOCUMENT_ID}/")

    # Nothing could be read: the indicator says so, and the turn still answers.
    assert '"output":{"state":"error","kind":"docs_links_unreadable"}' in content
    assert "Here is my answer." in content
    assert (
        f"The Docs document linked at {DOCS_BASE_URL}docs/{DOCUMENT_ID}/ could not be read: "
        "the user does not have access to this document."
    ) in model_instructions[0]
    line = _log_line(json_logs, "docs_fetch_forbidden")
    assert line["status_code"] == status.HTTP_403_FORBIDDEN
    assert "formatted_content" in line["hint"]
    assert not ChatConversationAttachment.objects.filter(conversation=conversation).exists()


@respx.mock
def test_docs_link_rate_limited_tells_model_docs_is_unavailable(
    api_client, conversation, model_instructions
):
    """A 429 from Docs on a pasted link reads as Docs being unavailable, as before."""
    respx.get(_formatted_content_url(DOCUMENT_ID)).mock(
        return_value=httpx.Response(status.HTTP_429_TOO_MANY_REQUESTS)
    )

    content = _post_message(api_client, conversation, f"Read {DOCS_BASE_URL}docs/{DOCUMENT_ID}/")

    assert "Here is my answer." in content
    assert "could not be read: Docs is currently unavailable" in model_instructions[0]


@respx.mock
def test_docs_links_mixed_success_and_failure(
    api_client,
    conversation,
    albert_api,  # pylint: disable=unused-argument
    model_instructions,
    json_logs,
):
    """A readable link is used, and cited, even when another link of the same message fails."""
    respx.get(_formatted_content_url(DOCUMENT_ID)).mock(return_value=_docs_response())
    respx.get(_formatted_content_url(OTHER_DOCUMENT_ID)).mock(
        return_value=httpx.Response(status.HTTP_404_NOT_FOUND)
    )

    content = _post_message(
        api_client,
        conversation,
        f"Compare {DOCS_BASE_URL}docs/{DOCUMENT_ID}/ and {DOCS_BASE_URL}docs/{OTHER_DOCUMENT_ID}/",
    )

    assert "Here is my answer." in content
    assert '"output":{"state":"done"}' in content
    attachment = ChatConversationAttachment.objects.get(conversation=conversation)
    assert attachment.docs_document_id == DOCUMENT_ID
    # Only the document that was read is a source, streamed and stored.
    read_url = f"{DOCS_BASE_URL}docs/{DOCUMENT_ID}/"
    streamed_sources = [
        frame["url"]
        for line in content.splitlines()
        if line.startswith("data: {")
        and (frame := json.loads(line.removeprefix("data: ")))["type"] == "source-url"
    ]
    assert streamed_sources == [read_url]
    conversation.refresh_from_db()
    stored_sources = [
        part.url for part in conversation.messages[-1].parts if part.type == "source-url"
    ]
    assert stored_sources == [read_url]
    assert "The budget is 42 euros." in model_instructions[0]
    assert (
        f"{DOCS_BASE_URL}docs/{OTHER_DOCUMENT_ID}/ could not be read: "
        "the document does not exist or has been deleted."
    ) in model_instructions[0]
    line = _log_line(json_logs, "docs_links_read")
    assert (line["logger"], line["read"], line["failed"]) == ("chat.turn", 1, 1)
    # Counts only: neither the document title nor the pasted links reach the logs.
    assert "Meeting notes" not in str(json_logs())
    assert f"{DOCS_BASE_URL}docs/" not in str(json_logs())


def test_docs_links_fetched_in_parallel(api_client, conversation, model_instructions):
    """Links are fetched concurrently: each fetch waits for the other before answering."""
    barrier = asyncio.Barrier(2)

    async def fetch_document_markdown(_self, document_id, _session):
        await asyncio.wait_for(barrier.wait(), timeout=5)
        raise DocsFetchError(
            DocsFetchFailure.NOT_FOUND
            if document_id == OTHER_DOCUMENT_ID
            else DocsFetchFailure.FORBIDDEN
        )

    with mock.patch.object(DocsClient, "fetch_document_markdown", fetch_document_markdown):
        content = _post_message(
            api_client,
            conversation,
            f"Compare {DOCS_BASE_URL}docs/{DOCUMENT_ID}/ and "
            f"{DOCS_BASE_URL}docs/{OTHER_DOCUMENT_ID}/",
        )

    assert "Here is my answer." in content
    instructions = model_instructions[0]
    assert instructions.index(f"docs/{DOCUMENT_ID}/ could not be read: the user does not") < (
        instructions.index(f"docs/{OTHER_DOCUMENT_ID}/ could not be read: the document does")
    )


@respx.mock
def test_docs_link_oversize_document_rejected(
    api_client, conversation, settings, model_instructions
):
    """A document over ATTACHMENT_MAX_SIZE is not stored and the model is told why."""
    settings.ATTACHMENT_MAX_SIZE = 10
    respx.get(_formatted_content_url(DOCUMENT_ID)).mock(return_value=_docs_response())

    content = _post_message(api_client, conversation, f"Read {DOCS_BASE_URL}docs/{DOCUMENT_ID}/")

    assert "Here is my answer." in content
    assert "the document is too large to be read." in model_instructions[0]
    assert not ChatConversationAttachment.objects.filter(conversation=conversation).exists()


@respx.mock
def test_docs_link_storage_failure_does_not_abort_turn(
    api_client, conversation, model_instructions, json_logs
):
    """A failure to save the snapshot becomes a note for the model and the turn still answers."""
    respx.get(_formatted_content_url(DOCUMENT_ID)).mock(return_value=_docs_response())

    with mock.patch.object(
        default_storage,
        "save",
        side_effect=ClientError({"Error": {"Code": "500"}}, "PutObject"),
    ):
        content = _post_message(
            api_client, conversation, f"Read {DOCS_BASE_URL}docs/{DOCUMENT_ID}/"
        )

    assert "Here is my answer." in content
    assert (
        f"The Docs document linked at {DOCS_BASE_URL}docs/{DOCUMENT_ID}/ could not be read: "
        "the document could not be saved to the conversation; the user can try again later."
    ) in model_instructions[0]
    assert _log_line(json_logs, "docs_snapshot_store_failed")["document_id"] == str(DOCUMENT_ID)
    assert not ChatConversationAttachment.objects.filter(conversation=conversation).exists()


@respx.mock
def test_docs_link_database_failure_does_not_abort_turn(
    api_client, conversation, model_instructions
):
    """A failure to record the snapshot deletes its stored file and the turn still answers."""
    respx.get(_formatted_content_url(DOCUMENT_ID)).mock(return_value=_docs_response())
    saved_keys = []
    save = default_storage.save

    def recording_save(name, content):
        saved_keys.append(save(name, content))
        return saved_keys[-1]

    with (
        mock.patch.object(default_storage, "save", side_effect=recording_save),
        mock.patch.object(
            ChatConversationAttachment.objects, "acreate", side_effect=DatabaseError("boom")
        ),
    ):
        content = _post_message(
            api_client, conversation, f"Read {DOCS_BASE_URL}docs/{DOCUMENT_ID}/"
        )

    assert "Here is my answer." in content
    assert "the document could not be saved to the conversation" in model_instructions[0]
    assert len(saved_keys) == 1
    assert not default_storage.exists(saved_keys[0])


@respx.mock
def test_docs_link_empty_document_rejected(api_client, conversation, model_instructions):
    """An empty Docs document is not stored and the model is told it is empty."""
    respx.get(_formatted_content_url(DOCUMENT_ID)).mock(return_value=_docs_response(content=""))

    content = _post_message(api_client, conversation, f"Read {DOCS_BASE_URL}docs/{DOCUMENT_ID}/")

    assert "Here is my answer." in content
    assert (
        f"The Docs document linked at {DOCS_BASE_URL}docs/{DOCUMENT_ID}/ could not be read: "
        "the document is empty."
    ) in model_instructions[0]
    assert not ChatConversationAttachment.objects.filter(conversation=conversation).exists()


@respx.mock
@pytest.mark.usefixtures("albert_api")
def test_docs_links_over_limit_are_explained_to_the_model(
    api_client, conversation, settings, model_instructions, json_logs
):
    """Links over the limit are not read, and the model is told which ones."""
    settings.DOCS_LINKS_MAX_PER_MESSAGE = 1
    docs_route = respx.get(_formatted_content_url(DOCUMENT_ID)).mock(return_value=_docs_response())
    other_route = respx.get(_formatted_content_url(OTHER_DOCUMENT_ID))

    content = _post_message(
        api_client,
        conversation,
        f"Compare {DOCS_BASE_URL}docs/{DOCUMENT_ID}/ and {DOCS_BASE_URL}docs/{OTHER_DOCUMENT_ID}/",
    )

    assert docs_route.call_count == 1
    assert not other_route.called
    assert f'"documents":[{{"identifier":"{DOCS_BASE_URL}docs/{DOCUMENT_ID}/"}}]' in content
    assert (
        f"The Docs document linked at {DOCS_BASE_URL}docs/{OTHER_DOCUMENT_ID}/ could not be read: "
        "too many Docs links were pasted in one message"
    ) in model_instructions[0]
    line = _log_line(json_logs, "docs_links_over_limit")
    assert (line["ignored"], line["limit"]) == (1, 1)


def test_docs_link_unexpected_error_does_not_abort_turn(
    api_client, conversation, model_instructions, json_logs
):
    """An unforeseen error reading a link becomes a note, without its text in the logs."""

    async def fetch_document_markdown(_self, _document_id, _session):
        raise RuntimeError("The budget is 42 euros.")

    with mock.patch.object(DocsClient, "fetch_document_markdown", fetch_document_markdown):
        content = _post_message(
            api_client, conversation, f"Read {DOCS_BASE_URL}docs/{DOCUMENT_ID}/"
        )

    assert "Here is my answer." in content
    assert "could not be read: Docs is currently unavailable" in model_instructions[0]
    line = _log_line(json_logs, "docs_snapshot_failed")
    assert (line["document_id"], line["error_type"]) == (str(DOCUMENT_ID), "RuntimeError")
    assert "42 euros" not in str(json_logs())


@respx.mock
def test_docs_link_indexing_failure_keeps_previous_snapshot(
    api_client, conversation, model_instructions
):
    """When the new snapshot cannot be indexed, it is discarded and the previous one is kept."""
    conversation.collection_id = "123"
    conversation.save()
    old_key = f"{conversation.pk}/attachments/{uuid.uuid4()}.md"
    default_storage.save(old_key, BytesIO(b"Old content"))
    old_attachment = ChatConversationAttachmentFactory(
        conversation=conversation,
        uploaded_by=conversation.owner,
        key=old_key,
        file_name="Meeting notes.md",
        content_type="text/markdown",
        upload_state="ready",
        rag_document_id="111",
        is_indexed=True,
        docs_document_id=DOCUMENT_ID,
    )
    rag_delete_route = respx.delete(f"{ALBERT_URL}/documents/111")
    respx.post(f"{ALBERT_URL}/documents").mock(
        return_value=httpx.Response(status.HTTP_500_INTERNAL_SERVER_ERROR)
    )
    respx.get(_formatted_content_url(DOCUMENT_ID)).mock(
        return_value=_docs_response(content="The budget is now 50 euros.")
    )
    saved_keys = []
    save = default_storage.save

    def recording_save(name, content):
        saved_keys.append(save(name, content))
        return saved_keys[-1]

    with mock.patch.object(default_storage, "save", side_effect=recording_save):
        content = _post_message(
            api_client, conversation, f"Again: {DOCS_BASE_URL}docs/{DOCUMENT_ID}/"
        )

    assert '"state":"error"' in content
    assert not model_instructions
    assert not rag_delete_route.called
    assert list(
        ChatConversationAttachment.objects.filter(conversation=conversation).values_list(
            "pk", flat=True
        )
    ) == [old_attachment.pk]
    assert default_storage.exists(old_key)
    assert len(saved_keys) == 1
    assert not default_storage.exists(saved_keys[0])
