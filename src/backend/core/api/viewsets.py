"""API endpoints"""

import json
import uuid

from django.conf import settings
from django.contrib.postgres.search import TrigramSimilarity
from django.core.cache import cache
from django.db import connection, transaction
from django.db import models as db
from django.db.models.expressions import RawSQL
from django.db.models.functions import Greatest
from django.utils.text import slugify
from django.utils.translation import gettext_lazy as _

import rest_framework as drf
import structlog
from lasuite.tools.email import get_domain_from_email
from pydantic import BaseModel
from rest_framework import viewsets
from rest_framework.permissions import AllowAny

from core import models, permissions
from core.analytics import capture_event
from core.filters import remove_accents
from core.middleware import is_maintenance_active

from chat.connectors.datagouv import DATAGOUV_SLUG
from chat.models import ChatProjectAccess
from chat.permissions import ProjectSharingEnabled
from chat.rate_limiting import AtomicWindowThrottle

from . import serializers

logger = structlog.get_logger(__name__)

# pylint: disable=too-many-ancestors


class NestedGenericViewSet(viewsets.GenericViewSet):
    """
    A generic Viewset aims to be used in a nested route context.
    e.g: `/api/v1.0/resource_1/<resource_1_pk>/resource_2/<resource_2_pk>/`

    It allows to define all url kwargs and lookup fields to perform the lookup.
    """

    lookup_fields: list[str] = ["pk"]
    lookup_url_kwargs: list[str] = []

    def __getattribute__(self, item):
        """
        This method is overridden to allow to get the last lookup field or lookup url kwarg
        when accessing the `lookup_field` or `lookup_url_kwarg` attribute. This is useful
        to keep compatibility with all methods used by the parent class `GenericViewSet`.
        """
        if item in ["lookup_field", "lookup_url_kwarg"]:
            return getattr(self, item + "s", [None])[-1]

        return super().__getattribute__(item)

    def get_queryset(self):
        """
        Get the list of items for this view.

        `lookup_fields` attribute is enumerated here to perform the nested lookup.
        """
        queryset = super().get_queryset()

        # The last lookup field is removed to perform the nested lookup as it corresponds
        # to the object pk, it is used within get_object method.
        lookup_url_kwargs = (
            self.lookup_url_kwargs[:-1] if self.lookup_url_kwargs else self.lookup_fields[:-1]
        )

        filter_kwargs = {}
        for index, lookup_url_kwarg in enumerate(lookup_url_kwargs):
            if lookup_url_kwarg not in self.kwargs:
                raise KeyError(
                    f"Expected view {self.__class__.__name__} to be called with a URL "
                    f'keyword argument named "{lookup_url_kwarg}". Fix your URL conf, or '
                    "set the `.lookup_fields` attribute on the view correctly."
                )

            filter_kwargs.update({self.lookup_fields[index]: self.kwargs[lookup_url_kwarg]})

        return queryset.filter(**filter_kwargs)


class SerializerPerActionMixin:
    """
    A mixin to allow to define serializer classes for each action.

    This mixin is useful to avoid to define a serializer class for each action in the
    `get_serializer_class` method.

    Example:
    ```
    class MyViewSet(SerializerPerActionMixin, viewsets.GenericViewSet):
        serializer_class = MySerializer
        list_serializer_class = MyListSerializer
        retrieve_serializer_class = MyRetrieveSerializer
    ```
    """

    def get_serializer_class(self):
        """
        Return the serializer class to use depending on the action.
        """
        if serializer_class := getattr(self, f"{self.action}_serializer_class", None):
            return serializer_class
        return super().get_serializer_class()


class Pagination(drf.pagination.PageNumberPagination):
    """Pagination to display no more than 100 objects per page sorted by creation date."""

    ordering = "-created_on"
    max_page_size = 200
    page_size_query_param = "page_size"


# Minimum trigram similarity between a user search and an email or a full name
USERS_SEARCH_SIMILARITY_THRESHOLD = 0.2
# Most typos an email search tolerates
USERS_SEARCH_MAX_EMAIL_DISTANCE = 3
# Longest argument Postgres' levenshtein() accepts
LEVENSHTEIN_MAX_LENGTH = 255


def set_trigram_similarity_threshold(threshold):
    """Set the threshold of the trigram `%` operator for the current transaction only.

    `is_local=true` keeps it from leaking to the next users of a pooled connection.
    """
    with connection.cursor() as cursor:
        cursor.execute(
            "SELECT set_config('pg_trgm.similarity_threshold', %s, true)", [str(threshold)]
        )


class UserListThrottleBurst(AtomicWindowThrottle):
    """Short-term limit on user searches."""

    scope = "user_list_burst"


class UserListThrottleSustained(AtomicWindowThrottle):
    """Long-term limit on user searches."""

    scope = "user_list_sustained"


class UserViewSet(drf.mixins.UpdateModelMixin, viewsets.GenericViewSet):
    """User ViewSet"""

    permission_classes = [permissions.IsSelf]
    queryset = models.User.objects.filter(is_active=True)
    serializer_class = serializers.UserSerializer
    pagination_class = None

    def get_permissions(self):
        """Searching users only serves project sharing."""
        if self.action == "list":
            return [permissions.IsSelf(), ProjectSharingEnabled()]
        return super().get_permissions()

    def get_throttles(self):
        """Throttle searches, which could otherwise enumerate accounts."""
        if self.action == "list":
            return [UserListThrottleBurst(), UserListThrottleSustained()]
        return super().get_throttles()

    def list(self, request, *args, **kwargs):
        """Find users to share a project with: GET /users/?q=<query>[&project_id=<id>].

        An email-like query (with "@") finds any user with this exact email,
        and those whose email is within a few typos of it among the caller's
        project mates and users of their email domain. Any other query matches
        emails and full names, only among these same people. So neither names
        nor guessed emails can be used to enumerate accounts. With `project_id`,
        a project of the caller, its members are left out.
        """
        query = remove_accents(request.query_params.get("q", "").strip())
        if not query:
            return drf.response.Response([])
        if len(query) < settings.API_USERS_SEARCH_QUERY_MIN_LENGTH:
            raise drf.exceptions.ValidationError(
                {
                    "q": [
                        _("Type at least %(count)d characters.")
                        % {"count": settings.API_USERS_SEARCH_QUERY_MIN_LENGTH}
                    ]
                }
            )
        if len(query) > settings.API_USERS_SEARCH_QUERY_MAX_LENGTH:
            raise drf.exceptions.ValidationError(
                {
                    "q": [
                        _("Type at most %(count)d characters.")
                        % {"count": settings.API_USERS_SEARCH_QUERY_MAX_LENGTH}
                    ]
                }
            )

        queryset = self.get_queryset().exclude(pk=request.user.pk)
        if project_id := request.query_params.get("project_id"):
            try:
                is_member = ChatProjectAccess.objects.filter(
                    project_id=uuid.UUID(project_id), user=request.user
                ).exists()
            except ValueError:
                is_member = False
            if not is_member:
                raise drf.exceptions.ValidationError({"project_id": [_("Unknown project.")]})
            queryset = queryset.exclude(project_accesses__project_id=project_id)

        users = self._search(queryset, query, request.user)
        return drf.response.Response(serializers.UserLightSerializer(users, many=True).data)

    @staticmethod
    def _search(queryset, query, user):
        """Return the users of `queryset` matching `query`, closest first."""
        limit = settings.API_USERS_LIST_LIMIT
        # The trigram indexes of migration 0017 are built on these expressions:
        # only a `%` filter on them uses the indexes.
        queryset = queryset.alias(
            unaccented_email=db.Func("email", function="f_unaccent", output_field=db.TextField()),
            unaccented_full_name=db.Func(
                "full_name", function="f_unaccent", output_field=db.TextField()
            ),
        )
        # The query goes through f_unaccent too: it expands letters the
        # query's accent removal keeps (ß -> ss), as on the columns.
        unaccented_query = db.Func(
            db.Value(query), function="f_unaccent", output_field=db.TextField()
        )
        proximity = db.Q(
            pk__in=ChatProjectAccess.objects.filter(
                project__in=ChatProjectAccess.objects.filter(user=user).values("project")
            ).values("user")
        )
        if domain := get_domain_from_email(user.email):
            proximity |= db.Q(email__endswith=f"@{domain}")
        with transaction.atomic():
            set_trigram_similarity_threshold(USERS_SEARCH_SIMILARITY_THRESHOLD)

            if "@" in query:
                # Both sides go through f_unaccent: it also expands letters the
                # query's accent removal keeps (ß -> ss). An expansion past what
                # levenshtein() accepts leaves the distance null: no match.
                return list(
                    queryset.filter(unaccented_email__trigram_similar=unaccented_query)
                    .annotate(
                        distance=RawSQL(
                            "CASE WHEN length(f_unaccent(email)) <= %s"
                            " AND length(f_unaccent(%s)) <= %s"
                            " THEN levenshtein(f_unaccent(email), f_unaccent(%s)) END",
                            (
                                LEVENSHTEIN_MAX_LENGTH,
                                query.lower(),
                                LEVENSHTEIN_MAX_LENGTH,
                                query.lower(),
                            ),
                        )
                    )
                    # Typos are only tolerated on people close to the caller:
                    # on anyone, guessed emails would enumerate accounts.
                    .filter(
                        db.Q(distance=0)
                        | (db.Q(distance__lte=USERS_SEARCH_MAX_EMAIL_DISTANCE) & proximity)
                    )
                    .order_by("distance", "email")[:limit]
                )

            return list(
                queryset.filter(
                    db.Q(unaccented_email__trigram_similar=unaccented_query)
                    | db.Q(unaccented_full_name__trigram_similar=unaccented_query)
                )
                .filter(proximity)
                .annotate(
                    similarity=Greatest(
                        TrigramSimilarity("unaccented_email", unaccented_query),
                        TrigramSimilarity("unaccented_full_name", unaccented_query),
                    )
                )
                .order_by("-similarity", "email")[:limit]
            )

    def perform_update(self, serializer):
        """Save, then report a connector opt-in that actually changed."""
        was_enabled = serializer.instance.allow_datagouv_connector
        user = serializer.save()
        if user.allow_datagouv_connector != was_enabled:
            capture_event(
                "connector_toggled",
                user.pk,
                properties={
                    "connector_id": DATAGOUV_SLUG,
                    "enabled": user.allow_datagouv_connector,
                },
            )

    @drf.decorators.action(
        detail=False,
        methods=["get"],
        url_name="me",
        url_path="me",
        permission_classes=[permissions.IsAuthenticated],
    )
    def get_me(self, request):
        """
        Return information on currently logged user
        """
        context = {"request": request}

        return drf.response.Response(self.serializer_class(request.user, context=context).data)


class ConfigView(drf.views.APIView):
    """API ViewSet for sharing some public settings."""

    permission_classes = [AllowAny]

    def get(self, request):
        """
        GET /api/v1.0/config/
            Return a dictionary of public settings.
        """
        array_settings = [
            "STATUS_PAGE_URL",
            "ENVIRONMENT",
            "FRONTEND_CSS_URL",
            "FRONTEND_CONTACT_EMAIL",
            "FRONTEND_DOCUMENTATION_URL",
            "FRONTEND_HOMEPAGE_FEATURE_ENABLED",
            "FRONTEND_THEME",
            "MEDIA_BASE_URL",
            "POSTHOG_KEY",
            "LANGUAGES",
            "LANGUAGE_CODE",
            "SENTRY_DSN",
            "FEATURE_FLAGS",
            "FILE_UPLOAD_MODE",
            "FRONTEND_SILENT_LOGIN_ENABLED",
            "RELEASE",
        ]
        dict_settings = {}
        for setting in array_settings:
            _setting_value = getattr(settings, setting)
            if isinstance(_setting_value, BaseModel):
                dict_settings[setting] = _setting_value.model_dump(by_alias=True)
            else:
                dict_settings[setting] = getattr(settings, setting)

        dict_settings["theme_customization"] = self._load_theme_customization()

        dict_settings["chat_upload_accept"] = ",".join(settings.RAG_FILES_ACCEPTED_FORMATS)
        dict_settings["project_files_max_count"] = settings.PROJECT_FILES_MAX_COUNT
        dict_settings["project_images_max_count"] = settings.PROJECT_IMAGES_MAX_COUNT
        dict_settings["attachment_max_size"] = settings.ATTACHMENT_MAX_SIZE // (1024 * 1024)
        dict_settings["voice_prompt_enabled"] = bool(settings.VOICE_PROMPT_TRANSCRIPTION_HRID)
        dict_settings["voice_prompt_max_duration"] = settings.VOICE_PROMPT_MAX_DURATION

        dict_settings["status_banner"] = self._get_banner()
        dict_settings["maintenance"] = self._get_maintenance()

        # Expose Docs integration URL so the frontend can show/hide the "Edit in Docs" button
        dict_settings["DOCS_BASE_URL"] = settings.DOCS_BASE_URL

        return drf.response.Response(dict_settings)

    def _load_theme_customization(self):
        if not settings.THEME_CUSTOMIZATION_FILE_PATH:
            return {}

        cache_key = f"theme_customization_{slugify(settings.THEME_CUSTOMIZATION_FILE_PATH)}"
        theme_customization = cache.get(cache_key, {})
        if theme_customization:
            return theme_customization

        try:
            with open(settings.THEME_CUSTOMIZATION_FILE_PATH, "r", encoding="utf-8") as f:
                theme_customization = json.load(f)
        except FileNotFoundError:
            logger.error(
                "theme_customization_file_not_found",
                path=settings.THEME_CUSTOMIZATION_FILE_PATH,
            )
        except json.JSONDecodeError:
            logger.error(
                "theme_customization_file_invalid_json",
                path=settings.THEME_CUSTOMIZATION_FILE_PATH,
            )
        else:
            cache.set(
                cache_key,
                theme_customization,
                settings.THEME_CUSTOMIZATION_CACHE_TIMEOUT,
            )

        return theme_customization

    def _get_banner(self):
        """Return status banner from SiteConfiguration."""
        config = models.SiteConfiguration.get_solo()

        if not config.status_banner_visible:
            return None

        return {
            "level": config.status_banner_level,
            "title": config.status_banner_title,
            "content": config.status_banner_content,
        }

    def _get_maintenance(self):
        """Return maintenance state for the SPA, or None if inactive."""
        if not is_maintenance_active():
            return None

        config = models.MaintenanceMode.get_solo()
        return {
            "enabled": True,
            "message": config.message,
        }
