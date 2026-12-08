"""Chat application"""

from django.apps import AppConfig
from django.utils.translation import gettext_lazy as _


class ChatDefaultConfig(AppConfig):
    """Configuration class for the chat application."""

    name = "chat"
    app_label = "chat"
    verbose_name = _("chat application")

    def ready(self):
        """Connect the signal handlers and register the system checks."""
        import chat.checks  # noqa: PLC0415  # pylint: disable=import-outside-toplevel, unused-import
        import chat.signals  # noqa: PLC0415  # pylint: disable=import-outside-toplevel, unused-import
