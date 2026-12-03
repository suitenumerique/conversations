"""Permissions on projects, driven by the user's role (see `ChatProject.get_abilities`)."""

from rest_framework import exceptions, permissions

from core.feature_flags.helpers import is_feature_enabled

from chat.models import ChatProject


class ProjectAccessPermission(permissions.IsAuthenticated):
    """Allow an action on a project when the user's abilities include it.

    The viewset's queryset only holds projects the user has an access to, so a
    project without access is not found, and a missing ability is forbidden.
    """

    def has_object_permission(self, request, view, obj):
        """Check the ability named after the view action."""
        return obj.get_abilities(request.user).get(view.action, False)


class NestedProjectPermission(permissions.IsAuthenticated):
    """Check the user's ability on the project of a nested route (`project_pk`).

    The view maps its actions to abilities in `project_abilities`; actions it
    does not list need the `"default"` ability. A project the user has no
    access to is not found. The project, loaded with the user's role, is kept
    on `view.project`.
    """

    def has_permission(self, request, view):
        """Load the project for the user, then check the action's ability."""
        if not super().has_permission(request, view):
            return False
        project = (
            ChatProject.objects.for_user(request.user).filter(pk=view.kwargs["project_pk"]).first()
        )
        if project is None:
            raise exceptions.NotFound()
        view.project = project
        ability = view.project_abilities.get(view.action, view.project_abilities["default"])
        return project.get_abilities(request.user)[ability]


class ProjectAccessObjectPermission(permissions.IsAuthenticated):
    """Allow an action on a project access when the user's abilities on it include it."""

    def has_object_permission(self, request, view, obj):
        """Check the ability named after the view action."""
        return obj.get_abilities(request.user).get(view.action, False)


class ProjectSharingEnabled(permissions.BasePermission):
    """Allow sharing endpoints only to users with the `project_sharing` flag."""

    def has_permission(self, request, view):
        """Check the flag for the caller."""
        return is_feature_enabled(request.user, "project_sharing")
