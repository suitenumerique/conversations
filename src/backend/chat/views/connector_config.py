"""Connector configuration view."""

from rest_framework import permissions, status
from rest_framework.response import Response
from rest_framework.views import APIView

from chat import serializers
from chat.connectors.registry import offered_connectors


class ConnectorConfigurationView(APIView):
    """View for listing the connectors offered to the user."""

    permission_classes = [
        permissions.IsAuthenticated,
    ]

    def get(self, request):
        """Handle GET requests to list the user's connectors, never their URL.

        A connector behind a feature flag the user does not have is left out.

        Returns:
            Response: A response containing the list of offered connectors.
        """
        serializer = serializers.ConnectorConfigurationSerializer(
            {
                "connectors": offered_connectors(request.user),
            },
        )
        return Response(serializer.data, status=status.HTTP_200_OK)
