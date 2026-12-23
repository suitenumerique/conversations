"""Connector configuration view."""

from rest_framework import permissions, status
from rest_framework.response import Response
from rest_framework.views import APIView

from chat import serializers
from chat.connectors.registry import connector_definitions


class ConnectorConfigurationView(APIView):
    """View for listing the connectors the deployment declares."""

    permission_classes = [
        permissions.IsAuthenticated,
    ]

    def get(self, request):
        """Handle GET requests to list the declared connectors, never their URL.

        The results are not filtered by user: the frontend reads each connector's
        `feature_flag`, like its other flags, to show it only to its cohort.

        Returns:
            Response: A response containing the list of declared connectors.
        """
        serializer = serializers.ConnectorConfigurationSerializer(
            {
                "connectors": connector_definitions(),
            },
        )
        return Response(serializer.data, status=status.HTTP_200_OK)
