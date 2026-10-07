"""URL configuration for the core app."""

from django.conf import settings
from django.urls import include, path, re_path

from lasuite.oidc_login.urls import urlpatterns as oidc_urls
from rest_framework.routers import DefaultRouter

from core.api import viewsets
from core.authentication.views import OIDCLogoutCallbackView, OIDCLogoutView
from core.file_upload.enums import FileToLLMMode

from chat.views import (
    AssistantHealthView,
    ChatConversationAttachmentViewSet,
    ChatCooldownView,
    ChatProjectAccessViewSet,
    ChatProjectAttachmentViewSet,
    ChatProjectInvitationViewSet,
    ChatProjectViewSet,
    ChatViewSet,
    FileStreamView,
    LLMConfigurationView,
    ModelHealthView,
    VoicePromptTranscriptionView,
)

# - Main endpoints
router = DefaultRouter()
router.register("users", viewsets.UserViewSet, basename="users")
router.register("chats", ChatViewSet, basename="chats")
router.register("projects", ChatProjectViewSet, basename="projects")

conversation_router = DefaultRouter()
conversation_router.register(
    "attachments", ChatConversationAttachmentViewSet, basename="conversation-attachments"
)

project_router = DefaultRouter()
project_router.register("attachments", ChatProjectAttachmentViewSet, basename="project-attachments")
project_router.register("accesses", ChatProjectAccessViewSet, basename="project-accesses")
project_router.register("invitations", ChatProjectInvitationViewSet, basename="project-invitations")

urlpatterns = [
    path(
        f"api/{settings.API_VERSION}/",
        include(
            [
                *router.urls,
                # Before oidc_urls so they take precedence over the library views.
                path("logout/", OIDCLogoutView.as_view(), name="oidc_logout_custom"),
                path(
                    "logout-callback/",
                    OIDCLogoutCallbackView.as_view(),
                    name="oidc_logout_callback",
                ),
                *oidc_urls,
                path(
                    "llm-configuration/", LLMConfigurationView.as_view(), name="llm-configuration"
                ),
                path("model-health/", ModelHealthView.as_view(), name="model-health"),
                path("assistant-health/", AssistantHealthView.as_view(), name="assistant-health"),
                path("chat-cooldown/", ChatCooldownView.as_view(), name="chat-cooldown"),
                path(
                    "voice-prompt/transcriptions/",
                    VoicePromptTranscriptionView.as_view(),
                    name="voice-prompt-transcriptions",
                ),
                path(
                    "chats/<uuid:conversation_pk>/",
                    include(conversation_router.urls),
                ),
                path(
                    "projects/<uuid:project_pk>/",
                    include(project_router.urls),
                ),
            ]
            + (
                # Only allow file stream URL when configured for backend temporary URL mode
                [
                    re_path(
                        r"^file-stream/(?P<temporary_key>[a-zA-Z0-9_-]+)/$",
                        FileStreamView.as_view(),
                        name="file-stream",
                    ),
                ]
                if (
                    settings.FILE_TO_LLM_MODE == FileToLLMMode.BACKEND_TEMPORARY_URL
                    or settings.ENVIRONMENT == "test"
                )
                else []
            )
        ),
    ),
    path(f"api/{settings.API_VERSION}/config/", viewsets.ConfigView.as_view()),
]
