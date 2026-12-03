"""ViewSet for managing chat projects."""

from django.conf import settings
from django.db import transaction
from django.db.models import Prefetch, Q
from django.utils.module_loading import import_string

import structlog
from rest_framework import filters, viewsets

from core.analytics import capture_event
from core.api.viewsets import Pagination

from chat import models, serializers
from chat.permissions import ProjectAccessPermission
from chat.rate_limiting import ProjectCreateDailyThrottle, ProjectCreateHourlyThrottle
from chat.views.filters import TitleSearchFilter
from chat.views.helpers import _bulk_delete_s3_blobs

logger = structlog.get_logger(__name__)


class ChatProjectViewSet(viewsets.ModelViewSet):  # pylint: disable=too-many-ancestors
    """ViewSet for managing projects."""

    pagination_class = Pagination
    permission_classes = [ProjectAccessPermission]
    ordering = ["title"]
    ordering_fields = ["title", "created_at", "updated_at"]
    queryset = models.ChatProject.objects
    serializer_class = serializers.ChatProjectSerializer
    filter_backends = [filters.OrderingFilter, TitleSearchFilter]

    def get_queryset(self):
        """Return the projects the user has an access to, with their own conversations only.

        Conversations stay private to their author, even in a shared project.
        """
        if not self.request.user.is_authenticated:
            return self.queryset.none()

        # A separate attribute, not the `conversations` prefetch cache: DRF clears that
        # cache after an update, and the response would then list every member's.
        conversations_prefetch = Prefetch(  # Prefetch conversations ordered by most recent first
            "conversations",
            queryset=models.ChatConversation.objects.filter(owner=self.request.user).order_by(
                "-created_at"
            ),
            to_attr="author_conversations",
        )
        return self.queryset.for_user(self.request.user).prefetch_related(conversations_prefetch)

    def get_throttles(self):
        """Bound project creation with an hourly and a daily rate, per user."""
        if self.action == "create":
            return [ProjectCreateHourlyThrottle(), ProjectCreateDailyThrottle()]
        return super().get_throttles()

    @staticmethod
    def _event_properties(project):
        """Describe a project for analytics, without leaking its title."""
        return {
            "id": str(project.pk),
            "icon": project.icon,
            "color": project.color,
            "has_instructions": bool(project.llm_instructions),
        }

    def _capture(self, event, project):
        """Report a project lifecycle event, without leaking the project title."""
        capture_event(event, self.request.user.pk, properties=self._event_properties(project))

    def perform_create(self, serializer):
        """Create the project with its creator as owner, then report it."""
        with transaction.atomic():
            project = serializer.save(owner=self.request.user)
            models.ChatProjectAccess.objects.create(
                project=project, user=self.request.user, role=models.ProjectRoleChoices.OWNER
            )
        self._capture("project_created", project)

    def perform_update(self, serializer):
        """Update the project, then report it."""
        project = serializer.save()
        self._capture("project_updated", project)

    def perform_destroy(self, instance):
        """Delete a project, its conversations, RAG collections, and S3 blobs.

        ChatConversation.project uses on_delete=SET_NULL (to avoid accidental
        cascade), so we explicitly delete conversations here.

        The bulk QuerySet delete below bypasses ChatViewSet.perform_destroy,
        so we drop each child conversation's RAG collection here too -
        otherwise they would outlive the project. Backend failures are logged
        but do not block the user-facing delete - a dangling collection is
        preferable to a project the user cannot remove.

        S3 blobs for both project-level and child-conversation attachments are
        cleaned up before the DB cascade runs, since Django CASCADE drops
        attachment rows without touching object storage. Markdown companions
        have their own `.md` key; unique keys are deduplicated for historical
        companions that still share their key with the original.
        """
        # Every member's conversations, queried explicitly so the cleanup never depends
        # on how `get_queryset` prefetches them (it keeps only the requester's).
        conversations = models.ChatConversation.objects.filter(project=instance)
        # Same NULL-or-empty handling as ChatProjectAttachmentViewSet.get_queryset:
        # collection_id is CharField(null=True, blank=True), so both states exist.
        conversations_with_collection = conversations.exclude(
            Q(collection_id__isnull=True) | Q(collection_id="")
        )
        for conv in conversations_with_collection:
            try:
                backend_class = import_string(settings.RAG_DOCUMENT_SEARCH_BACKEND)
                backend_class(collection_id=conv.collection_id).delete_collection(
                    session=self.request.session,
                )
            except Exception:  # pylint: disable=broad-except
                logger.exception(
                    "rag_collection_delete_failed",
                    collection_id=conv.collection_id,
                    conversation_id=conv.pk,
                )

        # Collect all S3 keys (project + child conversations) before any DB
        # cascade so the queries still resolve to live rows.
        attachment_keys = set(instance.attachments.values_list("key", flat=True)) | set(
            models.ChatConversationAttachment.objects.filter(
                conversation__project=instance
            ).values_list("key", flat=True)
        )
        conversations.delete()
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
                    project_id=instance.pk,
                )
        _bulk_delete_s3_blobs(attachment_keys)
        # Snapshotted first because `instance.delete()` clears `instance.pk`, but
        # only reported once the delete succeeded, so a failed one stays silent.
        properties = self._event_properties(instance)
        instance.delete()
        capture_event("project_deleted", self.request.user.pk, properties=properties)
