"""Accesses of a project: who has which role, and how admins and owners change it."""

from django.conf import settings
from django.db import IntegrityError
from django.utils.translation import gettext_lazy as _

from rest_framework import exceptions, mixins, viewsets

from core.analytics import capture_event
from core.api.viewsets import Pagination

from chat import models, serializers
from chat.permissions import (
    NestedProjectPermission,
    ProjectAccessObjectPermission,
    ProjectSharingEnabled,
)
from chat.rate_limiting import ProjectShareDailyThrottle, ProjectShareHourlyThrottle
from chat.services.project_accesses import (
    LastOwnerError,
    MemberCapError,
    NotAllowedError,
    add_access,
    change_role,
    revoke_access,
)


class ChatProjectAccessViewSet(  # pylint: disable=too-many-ancestors
    mixins.ListModelMixin,
    mixins.CreateModelMixin,
    mixins.UpdateModelMixin,
    mixins.DestroyModelMixin,
    viewsets.GenericViewSet,
):
    """List, add, change and remove a project's accesses, for its admins and owners.

    Members only get the access count, from the project itself. Admins manage
    members and admins, owners manage everyone, and the last owner stays.
    """

    pagination_class = Pagination
    permission_classes = [
        ProjectSharingEnabled,
        NestedProjectPermission,
        ProjectAccessObjectPermission,
    ]
    project_abilities = {
        "default": "accesses_view",
        "create": "accesses_manage",
        "update": "accesses_manage",
        "partial_update": "accesses_manage",
        "destroy": "accesses_manage",
    }
    serializer_class = serializers.ChatProjectAccessSerializer
    queryset = models.ChatProjectAccess.objects
    project = None  # set by NestedProjectPermission, with the caller's role

    def get_queryset(self):
        """Return the project's accesses, oldest first.

        Going through the project's related manager gives every access the
        project loaded by the permission, so abilities reuse the caller's role.
        """
        return self.project.accesses.select_related("user").order_by("created_at")

    def get_throttles(self):
        """Bound adding people, which emails them, with an hourly and a daily rate."""
        if self.action == "create":
            return [ProjectShareHourlyThrottle(), ProjectShareDailyThrottle()]
        return super().get_throttles()

    def get_serializer_class(self):
        """Take a user on create, only a role otherwise."""
        if self.action == "create":
            return serializers.ChatProjectAccessCreateSerializer
        return super().get_serializer_class()

    def get_serializer_context(self):
        """Give serializers the project of the route."""
        context = super().get_serializer_context()
        context["project"] = self.project
        return context

    def _capture(self, event, access, role):
        """Report an access change with ids and roles only."""
        capture_event(
            event,
            self.request.user.pk,
            properties={"project_id": str(access.project_id), "role": role},
        )

    def perform_create(self, serializer):
        """Add the access if the caller may grant that role and the project is not full."""
        role = serializer.validated_data["role"]
        if role not in models.MANAGEABLE_PROJECT_ROLES.get(
            self.project.get_role(self.request.user), []
        ):
            raise exceptions.PermissionDenied(_("You cannot grant this role."))
        try:
            access = add_access(
                self.project, serializer.validated_data["user"], role, issuer=self.request.user
            )
        except MemberCapError as error:
            raise exceptions.ValidationError(
                {
                    "user": [
                        _("This project already has the maximum of %(count)d members.")
                        % {"count": settings.PROJECT_MAX_MEMBERS}
                    ]
                }
            ) from error
        except IntegrityError as error:  # added by someone else meanwhile
            raise exceptions.ValidationError(
                {"user": [_("This user already has access to the project.")]}
            ) from error
        serializer.instance = access
        self._capture("project_access_added", access, role)

    def perform_update(self, serializer):
        """Change the role if the caller may give it, keeping the last owner."""
        access = serializer.instance
        role = serializer.validated_data.get("role", access.role)
        if role == access.role:
            return
        if role not in access.get_abilities(self.request.user)["set_role_to"]:
            raise exceptions.PermissionDenied(_("You cannot grant this role."))
        try:
            change_role(access, role, caller=self.request.user)
        except NotAllowedError as error:
            raise exceptions.PermissionDenied(_("You cannot grant this role.")) from error
        except LastOwnerError as error:
            raise exceptions.PermissionDenied(_("A project needs at least one owner.")) from error
        self._capture("project_access_updated", access, role)

    def perform_destroy(self, instance):
        """Remove the access and move the user's conversations to "Your chats"."""
        try:
            revoke_access(instance, caller=self.request.user)
        except NotAllowedError as error:
            raise exceptions.PermissionDenied() from error
        except LastOwnerError as error:
            raise exceptions.PermissionDenied(_("A project needs at least one owner.")) from error
        self._capture("project_access_removed", instance, instance.role)
