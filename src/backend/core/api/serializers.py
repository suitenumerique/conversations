"""Client serializers for the conversations core app."""

from rest_framework import serializers

from core import models


class UserLightSerializer(serializers.ModelSerializer):
    """What other users may see of a user, e.g. in search results."""

    class Meta:
        model = models.User
        fields = ["id", "email", "full_name", "short_name"]
        read_only_fields = fields


class UserSerializer(serializers.ModelSerializer):
    """Serialize users."""

    class Meta:
        model = models.User
        fields = [
            "id",
            "allow_conversation_analytics",
            "allow_datagouv_connector",
            "allow_smart_web_search",
            "email",
            "full_name",
            "short_name",
            "language",
            "sub",
        ]
        read_only_fields = ["id", "email", "full_name", "short_name", "sub"]
