"""ViewSet for managing chat projects."""

from django.db import transaction
from django.db.models import Prefetch
from django.shortcuts import get_object_or_404
from django.utils.translation import gettext_lazy as _

from rest_framework import exceptions, filters, status, viewsets
from rest_framework.decorators import action
from rest_framework.response import Response

from core.analytics import capture_event
from core.api.viewsets import Pagination

from chat import models, serializers
from chat.permissions import ProjectAccessPermission
from chat.rate_limiting import ProjectCreateDailyThrottle, ProjectCreateHourlyThrottle
from chat.services.project_accesses import (
    LastOwnerError,
    NotAllowedError,
    delete_project,
    revoke_access,
)
from chat.views.filters import TitleSearchFilter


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
        """Delete the project, its files and RAG collection; keep every conversation.

        Each member's conversations move to "Your chats", without the project's
        instructions or files.
        """
        # Snapshotted first because the delete clears `instance.pk`, but only
        # reported once the delete succeeded, so a failed one stays silent.
        properties = self._event_properties(instance)
        try:
            delete_project(instance, caller=self.request.user)
        except NotAllowedError as error:
            raise exceptions.PermissionDenied() from error
        capture_event("project_deleted", self.request.user.pk, properties=properties)

    @action(detail=True, methods=["post"])
    def leave(self, request, pk=None):  # pylint: disable=unused-argument
        """Leave the project: the caller's conversations move to "Your chats".

        Not behind the sharing flag: the flag is checked on whoever shares, so
        a user without it may still be in a shared project.
        """
        project = self.get_object()
        try:
            # 404, not 500, when a concurrent leave removed the access meanwhile
            revoke_access(get_object_or_404(project.accesses, user=request.user))
        except LastOwnerError as error:
            raise exceptions.PermissionDenied(_("A project needs at least one owner.")) from error
        capture_event("project_left", request.user.pk, properties={"project_id": str(project.pk)})
        return Response(status=status.HTTP_204_NO_CONTENT)
