"""Unit tests for ChatConversationSerializer derived fields."""

# pylint: disable=missing-function-docstring, redefined-outer-name, unused-argument

import pytest
from rest_framework import serializers as drf_serializers
from rest_framework.test import APIRequestFactory

from core.file_upload.enums import AttachmentStatus

from chat import serializers
from chat.ai_sdk_types import FileUIPart, TextUIPart, UIMessage
from chat.factories import (
    ChatConversationFactory,
    ChatProjectAccessFactory,
    ChatProjectAttachmentFactory,
    ChatProjectFactory,
)
from chat.llm_configuration import LLModel, LLMProvider
from chat.models import ChatConversation

pytestmark = pytest.mark.django_db


def _image_message(name: str, msg_id: str = "1") -> UIMessage:
    return UIMessage(
        id=msg_id,
        role="user",
        parts=[
            TextUIPart(text="here", type="text"),
            FileUIPart(type="file", filename=name, mediaType="image/png", url=f"/media-key/{name}"),
        ],
    )


def _make_llm(hrid: str, supports_image: bool) -> LLModel:
    return LLModel(
        hrid=hrid,
        model_name=f"{hrid}-llm",
        human_readable_name=hrid,
        is_active=True,
        supports_image=supports_image,
        system_prompt="ok",
        tools=[],
        provider=LLMProvider(hrid=f"{hrid}-provider", base_url="https://x", api_key="k"),
    )


@pytest.fixture(name="llm_configs", autouse=True)
def llm_configs_fixture(settings):
    settings.LLM_CONFIGURATIONS = {
        "vision-model": _make_llm("vision-model", supports_image=True),
        "text-only-model": _make_llm("text-only-model", supports_image=False),
    }


def test_images_skipped_false_when_no_images_and_no_project():
    conversation = ChatConversationFactory(model_hrid="text-only-model")
    data = serializers.ChatConversationSerializer(conversation).data
    assert data["images_skipped"] is False


def test_images_skipped_false_when_model_supports_image():
    project = ChatProjectFactory()
    ChatProjectAttachmentFactory(
        project=project,
        uploaded_by=project.owner,
        content_type="image/png",
        upload_state=AttachmentStatus.READY,
    )
    conversation = ChatConversationFactory(
        owner=project.owner,
        project=project,
        model_hrid="vision-model",
        messages=[_image_message("sample.png")],
    )
    data = serializers.ChatConversationSerializer(conversation).data
    assert data["images_skipped"] is False


def test_images_skipped_false_when_no_pinned_model():
    project = ChatProjectFactory()
    ChatProjectAttachmentFactory(
        project=project,
        uploaded_by=project.owner,
        content_type="image/png",
        upload_state=AttachmentStatus.READY,
    )
    conversation = ChatConversationFactory(
        owner=project.owner,
        project=project,
        model_hrid="",
        messages=[_image_message("sample.png")],
    )
    data = serializers.ChatConversationSerializer(conversation).data
    assert data["images_skipped"] is False


def test_images_skipped_true_for_text_model_with_project_images():
    project = ChatProjectFactory()
    ChatProjectAttachmentFactory(
        project=project,
        uploaded_by=project.owner,
        content_type="image/png",
        upload_state=AttachmentStatus.READY,
    )
    conversation = ChatConversationFactory(
        owner=project.owner, project=project, model_hrid="text-only-model"
    )
    data = serializers.ChatConversationSerializer(conversation).data
    assert data["images_skipped"] is True


def test_images_skipped_true_for_text_model_with_history_images_no_project():
    conversation = ChatConversationFactory(
        model_hrid="text-only-model",
        messages=[_image_message("sample.png")],
    )
    data = serializers.ChatConversationSerializer(conversation).data
    assert data["images_skipped"] is True


def test_images_skipped_false_for_text_model_with_only_text_attachments():
    project = ChatProjectFactory()
    ChatProjectAttachmentFactory(
        project=project,
        uploaded_by=project.owner,
        content_type="text/plain",
        upload_state=AttachmentStatus.READY,
    )
    conversation = ChatConversationFactory(
        owner=project.owner, project=project, model_hrid="text-only-model"
    )
    data = serializers.ChatConversationSerializer(conversation).data
    assert data["images_skipped"] is False


def test_images_skipped_ignores_non_ready_project_attachments():
    project = ChatProjectFactory()
    ChatProjectAttachmentFactory(
        project=project,
        uploaded_by=project.owner,
        content_type="image/png",
        upload_state=AttachmentStatus.PENDING,
    )
    conversation = ChatConversationFactory(
        owner=project.owner, project=project, model_hrid="text-only-model"
    )
    data = serializers.ChatConversationSerializer(conversation).data
    assert data["images_skipped"] is False


def _context(user):
    request = APIRequestFactory().post("/")
    request.user = user
    return {"request": request}


def test_update_title_keeps_columns_changed_since_read():
    """Renaming writes the title only: a detach or messages stored meanwhile stay."""
    project = ChatProjectFactory()
    conversation = ChatConversationFactory(owner=project.owner, project=project)
    ChatConversation.objects.filter(pk=conversation.pk).update(project=None)

    serializer = serializers.ChatConversationSerializer(
        conversation, data={"title": "Renamed"}, partial=True, context=_context(project.owner)
    )
    serializer.is_valid(raise_exception=True)
    serializer.save()

    conversation.refresh_from_db()
    assert conversation.title == "Renamed"
    assert conversation.title_set_by_user_at is not None
    assert conversation.project_id is None


def test_create_in_project_rejected_when_access_revoked_after_validation():
    """An access removed between validation and creation leaves no conversation behind."""
    access = ChatProjectAccessFactory()
    serializer = serializers.ChatConversationSerializer(
        data={"title": "New", "project": str(access.project_id)},
        context=_context(access.user),
    )
    serializer.is_valid(raise_exception=True)
    access.delete()

    with pytest.raises(drf_serializers.ValidationError):
        serializer.save()

    assert not ChatConversation.objects.filter(owner=access.user).exists()
