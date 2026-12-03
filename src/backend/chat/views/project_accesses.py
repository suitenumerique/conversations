"""Accesses of a project: who has which role."""

from rest_framework import mixins, viewsets

from core.api.viewsets import Pagination

from chat import models, serializers
from chat.permissions import NestedProjectPermission, ProjectSharingEnabled


class ChatProjectAccessViewSet(mixins.ListModelMixin, viewsets.GenericViewSet):
    """List a project's accesses, for its admins and owners.

    Members only get the access count, from the project itself.
    """

    pagination_class = Pagination
    permission_classes = [ProjectSharingEnabled, NestedProjectPermission]
    project_abilities = {"default": "accesses_view"}
    serializer_class = serializers.ChatProjectAccessSerializer
    queryset = models.ChatProjectAccess.objects

    def get_queryset(self):
        """Return the project's accesses, oldest first."""
        return (
            self.queryset.filter(project_id=self.kwargs["project_pk"])
            .select_related("user")
            .order_by("created_at")
        )
