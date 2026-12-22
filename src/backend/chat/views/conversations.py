"""Chat conversation viewset and related endpoints."""

import os
from datetime import timedelta

from django.conf import settings
from django.db.models import Exists, OuterRef
from django.http import StreamingHttpResponse
from django.utils import timezone
from django.utils.module_loading import import_string

import langfuse
import sentry_sdk
import structlog
from drf_spectacular.utils import PolymorphicProxySerializer, extend_schema
from rest_framework import decorators, filters, mixins, permissions, status, viewsets
from rest_framework.exceptions import MethodNotAllowed, PermissionDenied, ValidationError
from rest_framework.response import Response
from rest_framework.views import APIView

from core.api.viewsets import Pagination, SerializerPerActionMixin
from core.file_upload.enums import AttachmentStatus
from core.file_upload.mixins import AttachmentMixin

from chat import models, serializers
from chat.clients.pydantic_ai import AIAgentService
from chat.connectors.datagouv import DATAGOUV_SLUG
from chat.constants import IMAGE_MIME_PREFIX, SSE_MIME_TYPE
from chat.keepalive import stream_with_keepalive_async, stream_with_keepalive_sync
from chat.message_pages import UnknownCursorError, page_of_turns
from chat.model_routing import resolve_effective_model_hrid
from chat.parsers import SizeLimitedJSONParser
from chat.rate_limiting import (
    ChatCooldownThrottle,
    ConversationCreateDailyThrottle,
    ConversationCreateHourlyThrottle,
    get_cooldown_remaining,
)
from chat.serializers import ChatConversationRequestSerializer
from chat.views.edit_in_docs import EditInDocsMixin
from chat.views.filters import ProjectFilter, TitleSearchFilter
from chat.views.helpers import _bulk_delete_s3_blobs, conditional_refresh_oidc_token

logger = structlog.get_logger(__name__)

# Every line tracing one turn goes to this logger rather than the module's, so
# following a cycle is one filter (`chat.turn`) across the four modules that
# take part in it, and its level can be raised or lowered on its own.
turn_logger = structlog.get_logger("chat.turn")


class ChatAttachmentMixin(AttachmentMixin):  # pylint: disable=abstract-method
    """Mixin to handle attachment authorization for chat conversations."""

    @decorators.action(detail=True, methods=["post"], url_path="attachment-upload")
    def attachment_upload(self, request, *args, **kwargs):
        """Explicitly disable this action."""
        raise MethodNotAllowed("POST")

    @decorators.action(detail=True, methods=["get"], url_path="media-check")
    def media_check(self, request, *args, **kwargs):
        """Explicitly disable this action."""
        raise MethodNotAllowed("GET")

    def check_attachment_holder_permission(self, user, url_params, key):
        """
        Check if the user has permission to access the holder of the attachment.

        Only conversation files are served. Project files are refused to every
        role: they are shared between users and are not opened from the UI
        until a real malware scanner checks them.
        Raises PermissionDenied if the user does not have permission.
        """
        if not user.is_authenticated:
            raise PermissionDenied()

        holder_pk = url_params["pk"]

        # We don't need to check the ChatConversationAttachment here because
        # if the storage object exists, it means the attachment is linked to
        # the holder, which is verified by the ownership query below.
        if models.ChatConversation.objects.filter(pk=holder_pk, owner=user).exists():
            return

        raise PermissionDenied()


class ChatViewSet(  # pylint: disable=too-many-ancestors, abstract-method
    SerializerPerActionMixin,
    mixins.CreateModelMixin,
    mixins.RetrieveModelMixin,
    mixins.ListModelMixin,
    mixins.DestroyModelMixin,
    mixins.UpdateModelMixin,
    ChatAttachmentMixin,
    EditInDocsMixin,
    viewsets.GenericViewSet,
):
    """ViewSet for managing chat conversations.

    Provides endpoints to create, retrieve, list, update, and delete chat conversations.

    The chat conversations are filtered by the authenticated user.
    The `post_conversation` action allows sending messages to the chat and receiving a
    streaming response formatted as a Vercel AI SDK UI message stream,
    see https://ai-sdk.dev/docs/ai-sdk-ui/stream-protocol.
    """

    pagination_class = Pagination
    permission_classes = [permissions.IsAuthenticated]
    serializer_class = serializers.ChatConversationSerializer
    post_conversation_serializer_class = serializers.ChatConversationInputSerializer
    filter_backends = [filters.OrderingFilter, TitleSearchFilter, ProjectFilter]
    ordering = ["-created_at"]
    ordering_fields = ["created_at", "updated_at"]
    queryset = models.ChatConversation.objects  # defined to be used in AttachmentMixin

    @extend_schema(
        responses=PolymorphicProxySerializer(
            component_name="ChatConversationListItem",
            serializers=[
                serializers.ChatConversationListSerializer,
                serializers.ChatConversationSearchSerializer,
            ],
            resource_type_field_name=None,
            many=True,
        ),
        description=(
            "When the `title` query parameter is provided, returns search results "
            "with nested project info (id, title, icon) and no messages. "
            "Without `title`, returns the default conversation list (bare project id, "
            "no messages: read them from the retrieve endpoint)."
        ),
    )
    def list(self, request, *args, **kwargs):
        return super().list(request, *args, **kwargs)

    @extend_schema(parameters=[serializers.ConversationPageQuerySerializer])
    def retrieve(self, request, *args, **kwargs):
        """Return a conversation, with its latest turns only when `limit` is given."""
        query = serializers.ConversationPageQuerySerializer(data=request.query_params)
        query.is_valid(raise_exception=True)

        context = self.get_serializer_context()
        if settings.CONVERSATION_PAGINATION_ENABLED:
            context["message_limit"] = query.validated_data.get("limit")
        return Response(self.get_serializer(self.get_object(), context=context).data)

    @extend_schema(
        parameters=[serializers.ConversationMessagesQuerySerializer],
        responses=serializers.ConversationMessagesSerializer,
    )
    @decorators.action(
        methods=["get"],
        detail=True,
        url_path="messages",
        url_name="messages",
        # The list filters and page numbers do not apply to messages.
        filter_backends=[],
        pagination_class=None,
    )
    def list_messages(self, request, pk):  # pylint: disable=unused-argument
        """Return the turns that precede the message `before`, oldest first.

        Not tied to CONVERSATION_PAGINATION_ENABLED: a tab that loaded a page
        before the setting was turned off can still read the rest.
        """
        query = serializers.ConversationMessagesQuerySerializer(data=request.query_params)
        query.is_valid(raise_exception=True)

        try:
            messages, has_more = page_of_turns(
                self.get_object().messages,
                query.validated_data["limit"],
                query.validated_data["before"],
            )
        except UnknownCursorError as exc:
            raise ValidationError({"before": "Unknown message id."}) from exc

        return Response(
            {
                "messages": [message.model_dump(mode="json") for message in messages],
                "has_more": has_more,
            }
        )

    def get_serializer_class(self):
        """Return search serializer when filtering by title on list action."""

        # Search results only include nested project info
        if self.action == "list" and self.request.query_params.get("title"):
            return serializers.ChatConversationSearchSerializer
        if self.action == "list":
            return serializers.ChatConversationListSerializer
        # A single retrieval nests project (id, title, icon) so the client can
        # read the conversation's project without a second request.
        if self.action == "retrieve":
            return serializers.ChatConversationRetrieveSerializer
        return super().get_serializer_class()

    def get_queryset(self):
        """Return the queryset for the chat conversations."""
        if not self.request.user.is_authenticated:
            return self.queryset.none()

        qs = self.queryset.filter(owner=self.request.user)

        # Search results and retrieve use nested project info; post_conversation
        # needs project.llm_instructions — prefetch to avoid extra queries
        if self.request.query_params.get("title") or self.action in (
            "post_conversation",
            "retrieve",
        ):
            qs = qs.select_related("project")

        # Both list serializers only read these columns: skip loading the
        # large JSON ones (message history, usage) of every listed row.
        if self.action == "list":
            fields = ["id", "title", "created_at", "updated_at", "project"]
            if self.request.query_params.get("title"):
                fields += ["project__id", "project__title", "project__icon"]
            qs = qs.only(*fields)

        # A page of messages needs none of the other large JSON columns, nor the
        # project that a `title` parameter joins above.
        if self.action == "list_messages":
            qs = qs.select_related(None).only("id", "owner", "messages")

        # Avoid an extra query on the images_skipped serializer field: pre-compute
        # the existence check in an EXISTS subquery for retrieve.
        if self.action == "retrieve":
            qs = qs.annotate(
                _has_project_image=Exists(
                    models.ChatConversationAttachment.objects.filter(
                        project_id=OuterRef("project_id"),
                        content_type__startswith=IMAGE_MIME_PREFIX,
                        upload_state=AttachmentStatus.READY,
                    )
                )
            )
        return qs

    def get_permissions(self):
        """Return the permissions for the viewset."""
        if self.action in ["media_auth", "media_check"]:
            # Permission is checked in AttachmentMixin
            self.permission_classes = []
        return super().get_permissions()

    def get_throttles(self):
        """Throttle the chat completion endpoint and conversation creation.

        The completion endpoint carries the model-load cooldown; creation
        carries an hourly and a daily rate, both of which must allow the
        request, so that no account can fill the database on its own.
        """
        if self.action == "post_conversation":
            return [ChatCooldownThrottle()]
        if self.action == "create":
            return [ConversationCreateHourlyThrottle(), ConversationCreateDailyThrottle()]
        return super().get_throttles()

    def perform_destroy(self, instance):
        """Delete a conversation, its RAG collection, and S3-stored attachments.

        Order: RAG collection drop -> S3 blob cleanup -> DB cascade. Each step
        is best-effort: failures are logged but never block the user-facing
        delete. The collection drop covers all per-doc Albert state in one
        call, so we do not iterate `delete_document` on each attachment here.
        S3 cleanup is needed because Django CASCADE drops attachment rows
        without touching object storage. Markdown companions have their own
        `.md` key; unique keys are deduplicated upfront for historical
        companions that still share their key with the original.
        """
        if instance.collection_id:
            try:
                backend_class = import_string(settings.RAG_DOCUMENT_SEARCH_BACKEND)
                backend_class(collection_id=instance.collection_id).delete_collection(
                    session=self.request.session,
                )
            except Exception:  # pylint: disable=broad-except
                logger.exception(
                    "rag_collection_delete_failed",
                    collection_id=instance.collection_id,
                    conversation_id=instance.pk,
                )

        attachment_keys = set(instance.attachments.values_list("key", flat=True))
        _bulk_delete_s3_blobs(attachment_keys)

        instance.delete()

    @conditional_refresh_oidc_token
    @decorators.action(
        methods=["post"],
        detail=True,
        url_path="conversation",
        url_name="conversation",
        parser_classes=[SizeLimitedJSONParser],
    )
    def post_conversation(self, request, pk):  # pylint: disable=unused-argument
        """Handle POST requests to the chat endpoint.

        Args:
            request: The HTTP request object containing:
                - messages: List of message objects with role and content
            pk: The primary key of the chat conversation.

        Returns:
            StreamingHttpResponse: A streaming response containing the chat completion
        """
        query_params_serializer = ChatConversationRequestSerializer(data=request.query_params)
        query_params_serializer.is_valid(raise_exception=True)
        force_web_search = query_params_serializer.validated_data["force_web_search"]
        # The request still names data.gouv alone; #985 makes it a list of slugs.
        force_connectors = (
            [DATAGOUV_SLUG] if query_params_serializer.validated_data["force_datagouv"] else []
        )
        requested_model_hrid = query_params_serializer.validated_data["model_hrid"]

        # Every line of the turn, whatever module writes it, names the conversation.
        # So does a Sentry event: under ASGI, an error in the streamed response
        # is captured outside the task these log ids are bound in.
        structlog.contextvars.bind_contextvars(conversation_id=pk)
        sentry_sdk.set_tag("conversation_id", pk)
        # Only the deprecated `messages` list is counted: a non-zero count is a
        # tab still running the previous bundle. Drop it with that fallback.
        raw_messages = request.data.get("messages")
        turn_logger.info(
            "turn_requested",
            messages=len(raw_messages) if isinstance(raw_messages, list) else 0,
            model_hrid=requested_model_hrid or "default",
            force_web_search=force_web_search,
        )

        conversation = self.get_object()

        # Refuse the message while a project file is still being malware-scanned:
        # its content must not reach the model before the scan clears it. Only
        # this in-flight state blocks; terminal states (READY, SUSPICIOUS,
        # too-large, FAILED) and a not-yet-uploaded PENDING row do not, so a
        # rejected or abandoned file can't deadlock the project.
        #
        # An ANALYZING row is only counted while fresh. The scan runs off-process
        # if it exhausts its retries or the worker dies,
        # the callback never fires and the row stays
        # ANALYZING forever, permanently blocking every message in the project.
        # Past the window such a row is provably dead, so we stop blocking on it.
        # This is safe: the row never reaches READY, and only READY uploads are
        # fed to the model, so an unscanned file still can't reach it. Marking
        # the dead row terminal is separate periodic-recovery work.
        #
        # Indexing deliberately does NOT block: since indexing runs as a Celery
        # task it can take a while, and a user may well have a quick question
        # unrelated to the documents. A still-indexing file is simply not
        # searchable yet, and the frontend banner says so.
        if (
            conversation.project_id
            and models.ChatConversationAttachment.objects.filter(
                project_id=conversation.project_id,
                upload_state=AttachmentStatus.ANALYZING,
                updated_at__gte=timezone.now()
                - timedelta(seconds=settings.CELERY_TASK_TIME_LIMIT + 60),
            ).exists()
        ):
            return Response(
                {"error": "project_files_indexing"},
                status=status.HTTP_409_CONFLICT,
            )

        serializer = self.get_serializer(data=request.data)
        try:
            serializer.is_valid(raise_exception=True)
        except ValidationError as exc:
            # Log validation error, because it should not happen
            # If there is a problem, we need to fix the frontend or backend...
            # Only the field names: the error details echo the user's input.
            logger.error("frontend_input_invalid", fields=sorted(exc.detail))
            raise  # Let DRF handle the exception and return a 400 response

        # Only the new message is sent: the history is read from storage.
        user_message = serializer.validated_data["message"]

        # Pin the model the first time the conversation is exercised. Existing
        # conversations keep their pinned model so a recovered main model never
        # moves a chat already in progress. A conditional UPDATE with
        # model_hrid="" is the compare-and-set: only the first concurrent
        # request can pin, late peers re-read the winner.
        if not conversation.model_hrid:
            resolved = resolve_effective_model_hrid(requested_model_hrid)
            pinned = models.ChatConversation.objects.filter(
                pk=conversation.pk, model_hrid=""
            ).update(model_hrid=resolved)
            if pinned:
                conversation.model_hrid = resolved
            else:
                conversation.refresh_from_db(fields=["model_hrid"])

        # `updated_at` is auto_now; Django skips auto_now fields when
        # update_fields is set, so list it explicitly to preserve the bump.
        conversation.save(update_fields=["updated_at"])

        ai_service = AIAgentService(
            conversation=conversation,
            user=self.request.user,
            session=request.session,
            model_hrid=conversation.model_hrid,
            language=(
                self.request.user.language
                or self.request.LANGUAGE_CODE  # from the LocaleMiddleware
            ),
            # One id for the turn's log lines, Sentry events and Langfuse trace
            trace_id=structlog.contextvars.get_contextvars().get("request_id"),
        )

        # This environment variable allows switching between sync and async streaming modes
        # based on the server configuration. Tests run in sync mode (WSGI), while
        # production uses async mode (Uvicorn ASGI).
        is_async_mode = os.environ.get("PYTHON_SERVER_MODE", "sync") == "async"

        if is_async_mode:
            logger.debug("streaming_mode_selected", mode="async")
            base_stream = ai_service.stream_data_async(
                user_message,
                force_web_search=force_web_search,
                force_connectors=force_connectors,
            )
            # The keepalive loop ticks while the turn is blocked and producing
            # nothing, which is the only moment a turn can say it is still
            # running without saying anything else.
            streaming_content = stream_with_keepalive_async(base_stream, ai_service.beat)
        else:
            logger.debug("streaming_mode_selected", mode="sync")
            base_stream = ai_service.stream_data(
                user_message,
                force_web_search=force_web_search,
                force_connectors=force_connectors,
            )
            streaming_content = stream_with_keepalive_sync(base_stream, ai_service.beat_sync)

        turn_logger.info("streaming_response_opened", mode="async" if is_async_mode else "sync")
        response = StreamingHttpResponse(
            streaming_content,
            content_type=SSE_MIME_TYPE,
            headers={
                # Tells the Vercel AI SDK this is a v5 UI message stream.
                "x-vercel-ai-ui-message-stream": "v1",
                "X-Accel-Buffering": "no",  # Prevent nginx buffering
            },
        )
        return response

    @decorators.action(
        methods=["post"],
        detail=True,
        url_path="stop-streaming",
        url_name="stop-streaming",
    )
    def post_stop_streaming(self, request, pk):  # pylint: disable=unused-argument
        """Handle POST requests to stop streaming the chat conversation.

        This action will put a poison pill in the redis cache to stop any ongoing streaming.
        It is used to stop the streaming when the user decides to cancel the chat.

        Note:
            Leaving the page does not stop a turn: the server keeps it running
            so that a refreshed page can pick up the answer. This endpoint is
            how a user stops one; the turn checks for the flag as it runs.

        Args:
            request: The HTTP request object.
            pk: The primary key of the chat conversation.

        Returns:
            Response: A response indicating that the streaming has been stopped.
        """
        conversation = self.get_object()

        AIAgentService(
            conversation=conversation,
            user=self.request.user,
            model_hrid=None,  # model_hrid is not needed to stop streaming
            language=None,  # language is not needed to stop streaming
        ).stop_streaming()

        return Response({"status": "OK"}, status=status.HTTP_200_OK)

    @decorators.action(
        methods=["post"],
        detail=True,
        url_path="score-message",
        url_name="score-message",
    )
    def post_score_message(self, request, pk):  # pylint: disable=unused-argument
        """Handle POST requests to score a message in the chat conversation.

        This sends the score to Langfuse to the trace_id, which is extracted from the message_id.
        We enforce the unique score_id to be a combination of trace_id and user_id to avoid
        multiple scores from the same user for the same message (if the user changes the score
        it will be updated in Langfuse).

        Args:
            request: The HTTP request object containing:
                - message_id: The ID of the message to score.
                - score: The score to assign to the message (e.g., 1-5).
            pk: The primary key of the chat conversation.
        Returns:
            Response: A response indicating that the message has been scored.
        """
        _conversation = self.get_object()  # only to check permissions

        serializer = serializers.ChatMessageCategoricalScoreSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)

        message_id = serializer.validated_data["message_id"]
        name = serializer.validated_data["name"]
        value = serializer.validated_data["value"]

        if not message_id.startswith("trace-"):
            raise ValidationError("Invalid message_id, no trace attached.")

        trace_id = message_id[len("trace-") :]
        langfuse.get_client().create_score(
            name=name,
            value=value,
            trace_id=trace_id,
            score_id=f"{trace_id}-{self.request.user.pk}",
            data_type="CATEGORICAL",
        )

        return Response({"status": "OK"}, status=status.HTTP_200_OK)


class ChatCooldownView(APIView):
    """Return the remaining inference-load cooldown for the current user.

    Lets the frontend restore the cooldown state after a refresh, in a new tab,
    or when switching conversations, sourced from the authoritative cache value.
    """

    permission_classes = [permissions.IsAuthenticated]

    def get(self, request):
        """Return the seconds the user must still wait before sending again."""
        return Response({"cooldown_seconds": get_cooldown_remaining(request.user.pk)})
