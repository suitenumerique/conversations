"""Unit tests for the ChatProjectSerializer."""

import pytest
from rest_framework.test import APIRequestFactory

from core.factories import UserFactory

from chat import serializers
from chat.factories import ChatConversationFactory, ChatProjectAccessFactory, ChatProjectFactory
from chat.models import ChatProjectColor, ChatProjectIcon, ProjectRoleChoices

pytestmark = pytest.mark.django_db


def _context(user):
    """Return a serializer context with a request authenticated as `user`."""
    request = APIRequestFactory().post("/")
    request.user = user
    return {"request": request}


@pytest.fixture(name="request_context")
def request_context_fixture():
    """Return a serializer context with an authenticated request."""
    return _context(UserFactory())


def test_serialize_project():
    """Test serializing a project returns expected fields."""
    project = ChatProjectFactory(
        title="My project",
        llm_instructions="My custom instructions",
        color=ChatProjectColor.COLOR_2,
        icon=ChatProjectIcon.JUSTICE,
    )
    serializer = serializers.ChatProjectSerializer(project, context=_context(project.owner))
    data = serializer.data

    assert data["title"] == "My project"
    assert data["id"] == str(project.pk)
    assert data["icon"] == "justice"
    assert data["color"] == "color_2"
    assert data["llm_instructions"] == "My custom instructions"
    assert data["conversations"] == []
    assert "created_at" in data
    assert "updated_at" in data
    assert data["user_role"] == "owner"
    assert data["accesses_count"] == 1
    assert data["abilities"]["destroy"] is True


def test_serialize_project_with_conversations():
    """Test serializing a project includes nested conversations."""
    project = ChatProjectFactory()
    conversation = ChatConversationFactory(
        project=project, owner=project.owner, title="My conversation"
    )
    serializer = serializers.ChatProjectSerializer(project, context=_context(project.owner))
    data = serializer.data

    assert len(data["conversations"]) == 1
    assert data["conversations"][0] == {
        "id": str(conversation.pk),
        "title": "My conversation",
    }


def test_deserialize_valid_project(request_context):
    """Test deserializing valid project data."""
    data = {
        "title": "My Project",
        "icon": "star",
        "color": "color_2",
    }
    serializer = serializers.ChatProjectSerializer(data=data, context=request_context)

    assert serializer.is_valid()
    assert serializer.validated_data["title"] == "My Project"
    assert serializer.validated_data["icon"] == ChatProjectIcon.STAR
    assert serializer.validated_data["color"] == ChatProjectColor.COLOR_2


def test_deserialize_missing_title(request_context):
    """Test that title is required."""
    data = {
        "icon": ChatProjectIcon.FOLDER,
        "color": ChatProjectColor.COLOR_1,
    }
    serializer = serializers.ChatProjectSerializer(data=data, context=request_context)

    assert not serializer.is_valid()
    assert "title" in serializer.errors


def test_deserialize_invalid_icon(request_context):
    """Test that an invalid icon value is rejected."""
    data = {
        "title": "My Project",
        "icon": "invalid_icon",
        "color": ChatProjectColor.COLOR_1,
    }
    serializer = serializers.ChatProjectSerializer(data=data, context=request_context)

    assert not serializer.is_valid()
    assert "icon" in serializer.errors


def test_deserialize_invalid_color(request_context):
    """Test that an invalid color value is rejected."""
    data = {
        "title": "My Project",
        "icon": ChatProjectIcon.FOLDER,
        "color": "invalid_color",
    }
    serializer = serializers.ChatProjectSerializer(data=data, context=request_context)

    assert not serializer.is_valid()
    assert "color" in serializer.errors


def test_deserialize_title_max_length(request_context):
    """Test that a title exceeding 100 characters is rejected."""
    data = {
        "title": "X" * 101,
        "icon": ChatProjectIcon.FOLDER,
        "color": ChatProjectColor.COLOR_1,
    }
    serializer = serializers.ChatProjectSerializer(data=data, context=request_context)

    assert not serializer.is_valid()
    assert "title" in serializer.errors


def test_conversations_field_is_read_only(request_context):
    """Test that conversations cannot be set via input data."""
    data = {
        "title": "My Project",
        "icon": ChatProjectIcon.FOLDER,
        "color": ChatProjectColor.COLOR_1,
        "conversations": [{"id": "fake", "title": "fake"}],
    }
    serializer = serializers.ChatProjectSerializer(data=data, context=request_context)

    assert serializer.is_valid()
    assert "conversations" not in serializer.validated_data


def test_owner_is_not_an_input(request_context):
    """The owner is set by the view at creation, never from input data."""
    data = {
        "title": "My Project",
        "icon": ChatProjectIcon.FOLDER,
        "color": ChatProjectColor.COLOR_1,
        "owner": str(UserFactory().pk),
    }
    serializer = serializers.ChatProjectSerializer(data=data, context=request_context)

    assert serializer.is_valid()
    assert "owner" not in serializer.validated_data


def test_serialize_project_nests_only_the_requesting_users_conversations():
    """Without the view's prefetch, another member's conversations stay out too."""
    project = ChatProjectFactory()
    member = ChatProjectAccessFactory(project=project, role=ProjectRoleChoices.MEMBER).user
    ChatConversationFactory(project=project, owner=member)
    own = ChatConversationFactory(project=project, owner=project.owner)

    data = serializers.ChatProjectSerializer(project, context=_context(project.owner)).data

    assert [c["id"] for c in data["conversations"]] == [str(own.pk)]
