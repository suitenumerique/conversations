"""Serializers for chat application."""

from typing import Optional
from urllib.parse import quote

from django.conf import settings
from django.db import transaction
from django.utils import timezone
from django.utils.translation import gettext_lazy as _

from django_pydantic_field.rest_framework import SchemaField  # pylint: disable=no-name-in-module
from drf_spectacular.utils import extend_schema_field
from rest_framework import serializers

from core.feature_flags.helpers import frontend_feature_name
from core.file_upload.enums import AttachmentStatus, FileUploadMode
from core.file_upload.mime_types import resolve_markdown_content_type
from core.file_upload.utils import generate_upload_policy
from core.models import User, normalize_email

from chat import models, stream_chunks
from chat.ai_sdk_types import UIMessage
from chat.constants import IMAGE_MIME_PREFIX


class ChatConversationSerializer(serializers.ModelSerializer):
    """Serializer for chat conversations."""

    owner = serializers.HiddenField(default=serializers.CurrentUserDefault())
    messages = SchemaField(schema=list[UIMessage], read_only=True)
    images_skipped = serializers.SerializerMethodField(
        help_text=(
            "True when the conversation's pinned model can't read images and the"
            " conversation has at least one image — either in the parent project"
            " or anywhere in the message history. The frontend surfaces a soft"
            " banner so the user knows uploaded images are not being used by the"
            " current model."
        ),
    )

    class Meta:  # pylint: disable=missing-class-docstring
        model = models.ChatConversation
        fields = [
            "id",
            "title",
            "created_at",
            "updated_at",
            "messages",
            "owner",
            "project",
            "images_skipped",
        ]
        read_only_fields = [
            "id",
            "created_at",
            "updated_at",
            "messages",
            "images_skipped",
        ]

    @staticmethod
    @extend_schema_field(serializers.BooleanField)
    def get_images_skipped(obj) -> bool:
        """True iff the pinned model is text-only and any image exists in the conversation."""
        if not obj.model_hrid:
            return False
        model_config = settings.LLM_CONFIGURATIONS.get(obj.model_hrid)
        if not model_config or model_config.supports_image:
            return False
        # Project side: the retrieve view pre-computes this via an EXISTS
        # annotation; fall back to a per-row query otherwise.
        if obj.project_id is not None:
            cached = getattr(obj, "_has_project_image", None)
            has_project_image = (
                cached
                if cached is not None
                else models.ChatConversationAttachment.objects.filter(
                    project_id=obj.project_id,
                    content_type__startswith=IMAGE_MIME_PREFIX,
                    upload_state=AttachmentStatus.READY,
                ).exists()
            )
            if has_project_image:
                return True
        # History side: short-circuit on the first image found in the messages.
        # Local import: the turn modules pull heavy LLM deps we don't want at
        # serializer import time.
        from chat.turn.prompt import (  # noqa: PLC0415 # pylint: disable=import-outside-toplevel
            iter_image_attachments,
        )

        return any(True for _ in iter_image_attachments(obj.messages))

    def validate_project(self, project):
        """Ensure the current user has an access to the project, whatever its role."""
        if project and not project.get_abilities(self.context["request"].user)["chat"]:
            raise serializers.ValidationError("You do not have access to this project.")
        return project

    def create(self, validated_data):
        """Recheck the project access under the project lock before creating.

        `revoke_access` detaches the user's conversations under the same lock:
        without it, a conversation created meanwhile would stay in a project
        its owner no longer has access to.
        """
        project = validated_data.get("project")
        if project is None:
            return super().create(validated_data)
        with transaction.atomic():
            locked = models.ChatProject.objects.select_for_update().filter(pk=project.pk).first()
            if locked is None or not locked.accesses.filter(user=validated_data["owner"]).exists():
                raise serializers.ValidationError(
                    {"project": "You do not have access to this project."}
                )
            return super().create(validated_data)

    def update(self, instance, validated_data):
        # Project is immutable after creation — no moving or detaching
        if "project" in validated_data:
            raise serializers.ValidationError(
                {"project": "This field can only be set at creation time."}
            )
        # Save the title only: a full save would write back every column as it
        # was read, undoing a detach from the project or messages a turn stored
        # in the meantime.
        update_fields = ["updated_at"]
        if "title" in validated_data:
            # If title is being changed, mark it as user-set
            if validated_data["title"] != instance.title:
                instance.title_set_by_user_at = timezone.now()
                update_fields.append("title_set_by_user_at")
            instance.title = validated_data["title"]
            update_fields.append("title")
        instance.save(update_fields=update_fields)
        return instance


class ChatConversationInputSerializer(serializers.Serializer):
    """
    Used to serialize input from Vercel AI SDK when using conversation endpoint.

    See ChatViewSet().post_conversation(...) method for more details.
    """

    message = SchemaField(schema=UIMessage, required=False)
    # Deprecated: the whole message list, as the frontend sent it before
    # `message`. Kept for one release so tabs still running the previous
    # bundle can send; only its last message is used. Remove next release.
    messages = SchemaField(schema=list[UIMessage], required=False)

    def validate(self, attrs):
        """Keep only the new message, from `message` or the end of `messages`."""
        message = attrs.get("message") or next(reversed(attrs.get("messages") or []), None)
        if message is None:
            raise serializers.ValidationError({"message": "This field is required."})
        return {"message": message}

    def update(self, instance, validated_data):
        """Update method is not applicable in this context."""
        raise NotImplementedError("`update()` should not be used in this context.")

    def create(self, validated_data):
        """Create method is not applicable in this context."""
        raise NotImplementedError("`create()` should not be used in this context.")

    def validate_messages(self, messages):
        """Validate that messages is not empty."""
        if not messages:
            raise serializers.ValidationError("This list must not be empty.")
        return messages


class ChatConversationRequestSerializer(serializers.Serializer):
    """
    Used to serialize query parameters.

    See ChatViewSet().post_conversation(...) method for more details.
    """

    force_web_search = serializers.BooleanField(
        required=False,
        default=False,
        help_text="Force web search.",
    )
    force_datagouv = serializers.BooleanField(
        required=False,
        default=False,
        help_text="Force the DataGouv connector.",
    )
    model_hrid = serializers.CharField(
        required=False,
        default=None,
        help_text="HRID of the model to use for the conversation.",
        allow_blank=True,
        trim_whitespace=True,
    )

    def update(self, instance, validated_data):
        """Update method is not applicable in this context."""
        raise NotImplementedError("`update()` should not be used in this context.")

    def create(self, validated_data):
        """Create method is not applicable in this context."""
        raise NotImplementedError("`create()` should not be used in this context.")

    def validate_model_hrid(self, value):
        """Validate the model_hrid field."""
        value = value or None  # Convert empty string to None

        if value and value not in settings.LLM_CONFIGURATIONS:
            raise serializers.ValidationError("Invalid model_hrid.")

        return value


class LLModelSerializer(serializers.Serializer):  # pylint: disable=abstract-method
    """Serializer for LL models."""

    hrid = serializers.CharField(help_text="Human-readable ID of the model.")
    model_name = serializers.CharField(help_text="Name of the model.")
    human_readable_name = serializers.CharField(help_text="Human-readable name of the model.")
    icon = serializers.CharField(
        help_text="Icon representing the model.",
        allow_blank=True,
        required=False,
    )
    is_active = serializers.BooleanField(
        help_text="Indicates if the model is active and available for selection.",
        required=False,
        default=True,
    )
    supports_image = serializers.BooleanField(
        help_text="Whether the model can accept image inputs (multimodal).",
        required=False,
        default=False,
    )

    # Computed field to indicate if the model is the default model
    is_default = serializers.SerializerMethodField(
        help_text="Indicates if the model is the default model.",
    )

    @staticmethod
    @extend_schema_field(serializers.BooleanField)
    def get_is_default(obj) -> bool:
        """Check if the model is the default model."""
        return obj.hrid == settings.LLM_DEFAULT_MODEL_HRID


class ChatMessageCategoricalScoreSerializer(serializers.Serializer):  # pylint: disable=abstract-method
    """Serializer for chat message scores."""

    message_id = serializers.CharField(help_text="ID of the message to score.")
    name = serializers.HiddenField(default="sentiment")
    value = serializers.ChoiceField(
        choices=["positive", "negative"],
        help_text="Sentiment of the score.",
    )


class EditInDocsSerializer(serializers.Serializer):  # pylint: disable=abstract-method
    """Serializer for opening a single assistant message in Docs."""

    message_id = serializers.CharField(help_text="ID of the assistant message to edit in Docs.")


class LLMConfigurationSerializer(serializers.Serializer):  # pylint: disable=abstract-method
    """Serializer for LLM configuration."""

    models = LLModelSerializer(many=True)


class ConnectorSerializer(serializers.Serializer):  # pylint: disable=abstract-method
    """A declared connector, as the UI shows it: never its URL."""

    slug = serializers.CharField(help_text="Identifier of the connector, stable across releases.")
    name = serializers.CharField(help_text="Name of the connector, shown to the user.")
    description = serializers.DictField(
        child=serializers.CharField(),
        allow_null=True,
        help_text="One text per language code, and the `default` the others fall back to.",
    )
    icon = serializers.CharField(
        allow_null=True,
        help_text="Icon of the connector, as a base64 data URI.",
    )
    feature_flag = serializers.SerializerMethodField(
        help_text="Frontend name of the feature flag gating the connector, if any.",
    )

    @staticmethod
    @extend_schema_field(serializers.CharField(allow_null=True))
    def get_feature_flag(definition) -> str | None:
        """The flag under the name the frontend reads in FEATURE_FLAGS."""
        if definition.feature_flag is None:
            return None
        return frontend_feature_name(definition.feature_flag)


class ConnectorConfigurationSerializer(serializers.Serializer):  # pylint: disable=abstract-method
    """Serializer for the connector configuration."""

    connectors = ConnectorSerializer(many=True)


class ChatConversationAttachmentSerializer(serializers.ModelSerializer):
    """Serializer for chat conversation attachments."""

    url = serializers.SerializerMethodField()

    class Meta:  # pylint: disable=missing-class-docstring
        model = models.ChatConversationAttachment
        fields = [
            "id",
            "key",
            "content_type",
            "file_name",
            "size",
            "upload_state",
            "index_state",
            "url",
        ]
        read_only_fields = [
            "id",
            "key",
            "content_type",
            "file_name",
            "size",
            "upload_state",
            "index_state",
        ]

    def get_url(self, attachment) -> str | None:
        """Return the URL of the attachment."""
        if attachment.upload_state not in (
            AttachmentStatus.FILE_TOO_LARGE_TO_ANALYZE,
            AttachmentStatus.SUSPICIOUS,
            AttachmentStatus.READY,
        ):
            return None

        return f"{settings.MEDIA_BASE_URL}{settings.MEDIA_URL}{quote(attachment.key)}"


class CreateChatConversationAttachmentSerializer(serializers.ModelSerializer):
    """Serializer for creating chat conversation attachments.

    For presigned_url mode: returns 'policy' field with presigned URL for direct S3 upload
    For backend modes: does not return 'policy' field (upload handled via backend endpoint)
    """

    policy = serializers.SerializerMethodField()
    uploaded_by = serializers.HiddenField(default=serializers.CurrentUserDefault())
    key = serializers.CharField(read_only=True)  # Key is generated server-side
    # Blank is let through here so `validate` can resolve a markdown file from its name.
    content_type = serializers.CharField(max_length=100, allow_blank=True)

    class Meta:  # pylint: disable=missing-class-docstring
        model = models.ChatConversationAttachment
        fields = ["id", "key", "content_type", "file_name", "size", "policy", "uploaded_by"]

    def get_policy(self, attachment) -> str | None:
        """Return the policy (presigned URL) only for presigned_url mode."""
        upload_mode = settings.FILE_UPLOAD_MODE

        # Only return presigned URL in presigned_url mode
        if upload_mode == FileUploadMode.PRESIGNED_URL:
            return generate_upload_policy(attachment.key)

        return None

    def validate_size(self, size: Optional[int]) -> Optional[int]:
        """Validate that the size is not greater than the maximum allowed size."""
        if not size:
            return size

        if size > settings.ATTACHMENT_MAX_SIZE:
            max_size = settings.ATTACHMENT_MAX_SIZE // (1024 * 1024)
            raise serializers.ValidationError(
                f"File size exceeds the maximum limit of {max_size:d} MB."
            )

        return size

    def validate(self, attrs):
        """Derive a markdown file's type from its name, the browser may not know it."""
        attrs = super().validate(attrs)
        content_type = resolve_markdown_content_type(attrs["file_name"], attrs["content_type"])
        if not content_type:
            raise serializers.ValidationError(
                {"content_type": ["This field may not be blank."]}, code="blank"
            )
        attrs["content_type"] = content_type
        return attrs


class ChatProjectNestedSerializer(serializers.ModelSerializer):
    """Lightweight read-only serializer for nested project info in search results."""

    class Meta:  # pylint: disable=missing-class-docstring
        model = models.ChatProject
        fields = ["id", "title", "icon"]
        read_only_fields = ["id", "title", "icon"]


class ChatConversationRetrieveSerializer(ChatConversationSerializer):
    """Retrieve view: nest project as {id, title, icon} instead of the bare id.

    The default list/create keep the bare project id (leaner, and asserted by
    tests), but a single conversation retrieval nests it so the client can read
    project.id/title/icon - matching the search endpoint and the frontend
    contract (e.g. the project indexing banner needs the conversation's project).

    It also reads the chunks of a turn that has not landed, which is why the
    two fields below exist only here: a turn in flight, or one cut short, is
    something you see when you open a conversation, not something the list
    needs to know.
    """

    project = ChatProjectNestedSerializer(read_only=True)
    messages = serializers.SerializerMethodField(
        help_text=(
            "The stored messages, followed by the turn a chunk trail describes when one has"
            " not landed yet: an answer still being generated, or one an interruption cut"
            " short. The trailing answer carries `metadata.interrupted`."
        ),
    )
    is_streaming = serializers.SerializerMethodField(
        help_text=(
            "True while chunks are still arriving for this conversation. A client that left"
            " mid-answer comes back to a trail that looks the same either way; this says"
            " whether the answer is still coming, so the frontend can wait for it rather"
            " than call it lost."
        ),
    )

    class Meta(ChatConversationSerializer.Meta):  # pylint: disable=missing-class-docstring
        fields = ChatConversationSerializer.Meta.fields + ["is_streaming"]
        read_only_fields = ChatConversationSerializer.Meta.read_only_fields + ["is_streaming"]

    @staticmethod
    def _chunks(obj):
        """The conversation's leftover chunks, read once per conversation.

        Cached on the instance rather than re-queried: both fields below want
        the same rows, and a retrieve serializes one conversation.
        """
        if not hasattr(obj, "cached_stream_chunks"):
            obj.cached_stream_chunks = list(obj.stream_chunks.all())
            stream_chunks.describe(obj, obj.cached_stream_chunks)
        return obj.cached_stream_chunks

    @extend_schema_field(SchemaField(schema=list[UIMessage]))
    def get_messages(self, obj):
        """Stored messages, plus the turn the chunks describe if one is pending."""
        messages = list(obj.messages)
        messages.extend(stream_chunks.interrupted_messages(self._chunks(obj)))
        return [message.model_dump(mode="json") for message in messages]

    @extend_schema_field(serializers.BooleanField)
    def get_is_streaming(self, obj) -> bool:
        """True while a turn keeps appending chunks for this conversation."""
        return stream_chunks.is_live(self._chunks(obj))


class ChatConversationListSerializer(serializers.ModelSerializer):
    """Default list: the fields the sidebar shows, without the message history.

    Leaving `messages` and `images_skipped` out lets the view skip loading the
    large JSON columns of every listed conversation; a client reads both from
    the retrieve endpoint when it opens a conversation.
    """

    class Meta:  # pylint: disable=missing-class-docstring
        model = models.ChatConversation
        fields = ["id", "title", "created_at", "updated_at", "project"]
        read_only_fields = ["id", "title", "created_at", "updated_at", "project"]


class ChatConversationSearchSerializer(serializers.ModelSerializer):
    """Serializer for conversation search results with nested project info."""

    project = ChatProjectNestedSerializer(read_only=True)

    class Meta:  # pylint: disable=missing-class-docstring
        model = models.ChatConversation
        fields = ["id", "title", "created_at", "updated_at", "project"]
        read_only_fields = ["id", "title", "created_at", "updated_at", "project"]


class ChatConversationNestedSerializer(serializers.ModelSerializer):
    """Serializer for chat conversations."""

    class Meta:  # pylint: disable=missing-class-docstring
        model = models.ChatConversation
        fields = [
            "id",
            "title",
        ]
        read_only_fields = ["id", "title"]


class ChatProjectSerializer(serializers.ModelSerializer):
    """Serializer for projects."""

    LLM_INSTRUCTIONS_MAX_LENGTH = 4000  # prevent too large prompts, easier to handle here

    # Unbounded: the sidebar needs all conversations per project.
    # Projects are paginated at the view level, keeping payloads reasonable.
    conversations = serializers.SerializerMethodField()
    llm_instructions = serializers.CharField(
        max_length=LLM_INSTRUCTIONS_MAX_LENGTH, required=False, allow_blank=True
    )
    user_role = serializers.SerializerMethodField()
    accesses_count = serializers.SerializerMethodField()
    abilities = serializers.SerializerMethodField()

    class Meta:  # pylint: disable=missing-class-docstring
        model = models.ChatProject
        fields = [
            "id",
            "title",
            "created_at",
            "updated_at",
            "icon",
            "color",
            "llm_instructions",
            "conversations",
            "user_role",
            "accesses_count",
            "abilities",
        ]
        read_only_fields = [
            "id",
            "created_at",
            "updated_at",
        ]

    @extend_schema_field(ChatConversationNestedSerializer(many=True))
    def get_conversations(self, project):
        """The requesting user's conversations only, even in a shared project.

        Uses the `author_conversations` the project view prefetches; it survives the
        prefetch cache DRF clears after an update, which `conversations` would not.
        """
        try:
            conversations = project.author_conversations
        except AttributeError:
            conversations = project.conversations.filter(
                owner=self.context["request"].user
            ).order_by("-created_at")
        return ChatConversationNestedSerializer(conversations, many=True).data

    def get_user_role(self, project) -> str | None:
        """The current user's role on the project."""
        return project.get_role(self.context["request"].user)

    def get_accesses_count(self, project) -> int:
        """How many people have an access, for the "shared with N people" hint."""
        try:
            return project.accesses_count
        except AttributeError:
            return project.accesses.count()

    def get_abilities(self, project) -> dict[str, bool]:
        """What the current user may do on the project."""
        return project.get_abilities(self.context["request"].user)


class ProjectAccessUserSerializer(serializers.ModelSerializer):
    """The user holding a project access."""

    class Meta:  # pylint: disable=missing-class-docstring
        model = User
        fields = ["id", "full_name", "email"]
        read_only_fields = fields


class ChatProjectAccessSerializer(serializers.ModelSerializer):
    """A user's role on a project, and what the caller may do with it.

    Only the role is writable: an access never changes hands.
    """

    user = ProjectAccessUserSerializer(read_only=True)
    abilities = serializers.SerializerMethodField()

    class Meta:  # pylint: disable=missing-class-docstring
        model = models.ChatProjectAccess
        fields = ["id", "user", "role", "abilities"]
        read_only_fields = ["id", "user", "abilities"]

    def get_abilities(self, access) -> dict:
        """Return what the caller may do with this access."""
        return access.get_abilities(self.context["request"].user)


class ChatProjectAccessCreateSerializer(ChatProjectAccessSerializer):
    """Give an existing, active user a role on the project of the view."""

    user = serializers.PrimaryKeyRelatedField(queryset=User.objects.filter(is_active=True))
    # The model default does not reach `validated_data`: give it here, the view reads it.
    role = serializers.ChoiceField(
        choices=models.ProjectRoleChoices.choices, default=models.ProjectRoleChoices.MEMBER
    )

    def validate_user(self, user):
        """Refuse a user who already has an access to the project."""
        if self.context["project"].accesses.filter(user=user).exists():
            raise serializers.ValidationError(_("This user already has access to the project."))
        return user

    def to_representation(self, instance):
        """Show the created access like the list does."""
        return ChatProjectAccessSerializer(instance, context=self.context).data


class ChatProjectInvitationSerializer(serializers.ModelSerializer):
    """A pending invitation to a project, and what the caller may do with it.

    Only the role is writable: the email is fixed once invited.
    """

    abilities = serializers.SerializerMethodField()

    class Meta:  # pylint: disable=missing-class-docstring
        model = models.ChatProjectInvitation
        fields = ["id", "email", "role", "created_at", "is_expired", "abilities"]
        read_only_fields = ["id", "email", "created_at", "is_expired", "abilities"]

    def get_abilities(self, invitation) -> dict:
        """Return what the caller may do with this invitation."""
        return invitation.get_abilities(self.context["request"].user)


class ChatProjectInvitationCreateSerializer(ChatProjectInvitationSerializer):
    """Invite an email without an account to the project of the view."""

    class Meta(ChatProjectInvitationSerializer.Meta):
        read_only_fields = ["id", "created_at", "is_expired", "abilities"]
        # The unique (email, project) check is done in validate_email, project included
        validators = []

    def validate_email(self, email):
        """Refuse emails of existing accounts, and emails already invited.

        An invitation only becomes an access when its account is created, so one
        to a deactivated account would never be accepted: it is refused too. An
        expired invitation does not count: inviting again replaces it.
        """
        email = normalize_email(email)
        accounts_active = set(User.objects.filter(email=email).values_list("is_active", flat=True))
        if True in accounts_active:
            raise serializers.ValidationError(
                _("This email already belongs to a user: add them instead.")
            )
        if accounts_active:
            raise serializers.ValidationError(_("This account is deactivated."))
        if self.context["project"].invitations.valid().filter(email=email).exists():
            raise serializers.ValidationError(_("This email is already invited to the project."))
        return email


class ModelHealthItemSerializer(serializers.Serializer):  # pylint: disable=abstract-method
    """Single model health record."""

    provider = serializers.CharField()
    model_id = serializers.CharField()
    status = serializers.ChoiceField(choices=models.ModelHealth.Status.choices)
    created_at = serializers.DateTimeField()
    updated_at = serializers.DateTimeField()


class ModelHealthResponseSerializer(serializers.Serializer):  # pylint: disable=abstract-method
    """Wrapper for the model-health list response."""

    data = ModelHealthItemSerializer(many=True)


class AssistantHealthBannerSerializer(serializers.Serializer):  # pylint: disable=abstract-method
    """Single health banner item."""

    level = serializers.ChoiceField(choices=["info", "warning", "alert"])
    title = serializers.CharField()
    content = serializers.CharField()


class AssistantHealthSerializer(serializers.Serializer):  # pylint: disable=abstract-method
    """Response shape for the assistant-health endpoint."""

    banners = AssistantHealthBannerSerializer(many=True)
    blocked = serializers.BooleanField()
