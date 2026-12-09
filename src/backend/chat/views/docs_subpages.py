"""Views of the Docs sub-pages feature."""

import math
import uuid

from django.conf import settings
from django.core.exceptions import PermissionDenied
from django.http import Http404

from asgiref.sync import async_to_sync
from rest_framework import permissions, serializers, status
from rest_framework.response import Response
from rest_framework.views import APIView

from core.feature_flags.helpers import is_feature_enabled
from core.models import DocsSubpagesSettings

from chat.docs_client import DocsClient, DocsFetchError, DocsFetchFailure
from chat.docs_subpages.throttle import DocsRequestBucket

# Largest page size Docs accepts on its ``children`` listing.
MAX_CHILDREN_PAGE_SIZE = 200

_FAILURE_STATUS = {
    DocsFetchFailure.UNAUTHENTICATED: status.HTTP_401_UNAUTHORIZED,
    DocsFetchFailure.FORBIDDEN: status.HTTP_403_FORBIDDEN,
    DocsFetchFailure.NOT_FOUND: status.HTTP_404_NOT_FOUND,
}


def _rate_limited(retry_after: int) -> Response:
    """The contract's 429, with the wait in the body and the Retry-After header."""
    return Response(
        {"reason": DocsFetchFailure.RATE_LIMITED, "retry_after": retry_after},
        status=status.HTTP_429_TOO_MANY_REQUESTS,
        headers={"Retry-After": str(retry_after)},
    )


class DocsChildrenQuerySerializer(serializers.Serializer):  # pylint: disable=abstract-method
    """Pagination of the children listing; the page size is clamped, not refused."""

    page = serializers.IntegerField(min_value=1, default=1)
    page_size = serializers.IntegerField(required=False)

    def validate_page_size(self, value: int) -> int:
        """Clamp the page size to what Docs accepts."""
        return min(max(value, 1), MAX_CHILDREN_PAGE_SIZE)


class DocsChildSerializer(serializers.Serializer):  # pylint: disable=abstract-method
    """A listed sub-page, as the frontend reads it."""

    id = serializers.UUIDField()
    title = serializers.CharField()
    numchild = serializers.IntegerField()
    depth = serializers.IntegerField()
    excerpt = serializers.CharField()
    updated_at = serializers.DateTimeField(allow_null=True)


class DocsChildrenPageSerializer(serializers.Serializer):  # pylint: disable=abstract-method
    """A page of sub-pages, as the frontend reads it."""

    count = serializers.IntegerField()
    next_page = serializers.IntegerField(allow_null=True)
    results = DocsChildSerializer(many=True)


class DocsChildrenView(APIView):
    """List the direct children of a Docs document, as the user.

    Each call spends one request of the user's Docs budget; when it is empty the
    view answers 429 at once with ``retry_after`` and does not wait.
    """

    permission_classes = [permissions.IsAuthenticated]

    def get(self, request, document_id: uuid.UUID):
        """Return one page of the children of ``document_id``."""
        if not (
            settings.DOCS_BASE_URL
            and is_feature_enabled(request.user, "docs_link_fetching")
            and is_feature_enabled(request.user, "docs_subpages")
        ):
            raise Http404

        limits = DocsSubpagesSettings.get_solo()
        query = DocsChildrenQuerySerializer(data=request.query_params)
        query.is_valid(raise_exception=True)
        page_size = query.validated_data.get("page_size", limits.panel_page_size)

        bucket = DocsRequestBucket(request.user.pk, limits.docs_requests_per_minute)
        if wait := bucket.take():
            return _rate_limited(math.ceil(wait))

        try:
            children_page = async_to_sync(DocsClient().list_children)(
                document_id,
                request.session,
                page=query.validated_data["page"],
                page_size=page_size,
            )
        except PermissionDenied:
            return Response(
                {"reason": DocsFetchFailure.UNAUTHENTICATED}, status=status.HTTP_401_UNAUTHORIZED
            )
        except DocsFetchError as exc:
            if exc.reason == DocsFetchFailure.RATE_LIMITED:
                return _rate_limited(exc.retry_after)
            return Response(
                {"reason": exc.reason},
                status=_FAILURE_STATUS.get(exc.reason, status.HTTP_502_BAD_GATEWAY),
            )

        return Response(DocsChildrenPageSerializer(children_page).data)
