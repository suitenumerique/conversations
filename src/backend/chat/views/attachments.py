"""Attachment viewsets scoped to chat conversations and projects."""

from datetime import timedelta
from functools import partial
from uuid import uuid4

from django.conf import settings
from django.core.files.storage import default_storage
from django.db import transaction
from django.db.models import Q
from django.http import Http404
from django.utils import timezone
from django.utils.translation import gettext_lazy as _

import magic
import structlog
from lasuite.malware_detection import malware_detection
from rest_framework import decorators, mixins, permissions, status, viewsets
from rest_framework.exceptions import ValidationError
from rest_framework.response import Response

from core.analytics import capture_event
from core.api.viewsets import SerializerPerActionMixin
from core.file_upload import enums
from core.file_upload.enums import AttachmentStatus
from core.file_upload.mime_types import resolve_csv_content_type
from core.file_upload.mixins import AttachmentMixin
from core.file_upload.serializers import FileUploadSerializer

from chat import models, serializers
from chat.constants import IMAGE_MIME_PREFIX
from chat.enums import AttachmentIndexState
from chat.project_attachment_lifecycle import delete_project_attachment
from chat.tasks import index_project_attachment_task
from chat.views.helpers import _bulk_delete_s3_blobs

logger = structlog.get_logger(__name__)


class BaseAttachmentViewSet(
    SerializerPerActionMixin,
    mixins.CreateModelMixin,
    mixins.RetrieveModelMixin,
    viewsets.GenericViewSet,
):
    """Base viewset for attachment management (conversation or project scoped).

    Subclasses must define:
    - holder_field: FK field name on the attachment ("conversation" or "project")
    - holder_id_field: FK pk filter name ("conversation_id" or "project_id")
    - holder_pk_kwarg: URL kwarg name ("conversation_pk" or "project_pk")
    - holder_model: the Django model owning the attachments
    - malware_callbacks: dict with safe/unknown/unsafe dotted callback paths
    """

    pagination_class = None
    permission_classes = [permissions.IsAuthenticated]
    serializer_class = serializers.ChatConversationAttachmentSerializer
    create_serializer_class = serializers.CreateChatConversationAttachmentSerializer
    queryset = models.ChatConversationAttachment.objects

    # -- subclass configuration --
    holder_field: str
    holder_id_field: str  # "conversation_id" or "project_id"
    holder_pk_kwarg: str
    holder_model: type
    malware_callbacks: dict  # {"safe": "...", "unknown": "...", "unsafe": "..."}

    @property
    def _holder_pk(self):
        return self.kwargs[self.holder_pk_kwarg]

    def _check_holder_ownership(self):
        """Assert the current user owns the holder, or raise 404."""
        if not self.holder_model.objects.filter(
            pk=self._holder_pk,
            owner=self.request.user,
        ).exists():
            raise Http404

    def _malware_kwargs(self):
        """Extra kwargs forwarded to malware_detection.analyse_file callbacks."""
        return {self.holder_id_field: self._holder_pk}

    def get_queryset(self):
        """Return attachments scoped to the holder and owned by the current user."""
        return (
            self.queryset.filter(
                **{
                    self.holder_id_field: self._holder_pk,
                    f"{self.holder_field}__owner": self.request.user,
                }
            )
            if self.request.user.is_authenticated
            else self.queryset.none()
        )

    def get_serializer_context(self):
        """Pass the holder pk to the serializer context."""
        context = super().get_serializer_context()
        context[self.holder_pk_kwarg] = self._holder_pk
        return context

    def _upload_key(self, file_name):
        extension = file_name.rpartition(".")[-1] if "." in file_name else ""
        suffix = f".{extension}" if extension else ""
        return f"{self._holder_pk}/{AttachmentMixin.ATTACHMENTS_FOLDER}/{uuid4()}{suffix}"

    def perform_create(self, serializer):
        """Create a PENDING attachment record for the holder."""
        self._check_holder_ownership()

        serializer.save(
            **{self.holder_id_field: self._holder_pk},
            uploaded_by=self.request.user,
            upload_state=enums.AttachmentStatus.PENDING,
            key=self._upload_key(serializer.validated_data["file_name"]),
        )

    @decorators.action(detail=True, methods=["post"], url_path="upload-ended")
    def upload_ended(self, request, *args, **kwargs):
        """Start malware analysis after a successful upload."""
        attachment = self.get_object()

        if attachment.upload_state != AttachmentStatus.PENDING:
            raise ValidationError(
                {"attachment": "This action is only available for items in PENDING state."},
                code="upload-state-not-pending",
            )

        mime_detector = magic.Magic(mime=True)
        with default_storage.open(attachment.key, "rb") as file:
            mimetype = mime_detector.from_buffer(file.read(2048))
            size = file.size
        # libmagic cannot tell most CSV files from plain text: trust the .csv name.
        mimetype = resolve_csv_content_type(attachment.file_name, mimetype)

        original_type = attachment.content_type
        original_size = attachment.size
        self._mark_for_scan(attachment, mimetype, size)
        try:
            malware_detection.analyse_file(
                attachment.key,
                safe_callback=self.malware_callbacks["safe"],
                unknown_callback=self.malware_callbacks["unknown"],
                unsafe_callback=self.malware_callbacks["unsafe"],
                **self._malware_kwargs(),
            )
        except Exception:
            models.ChatConversationAttachment.objects.filter(
                pk=attachment.pk, upload_state=AttachmentStatus.ANALYZING
            ).update(
                upload_state=AttachmentStatus.PENDING,
                content_type=original_type,
                size=original_size,
            )
            raise

        serializer = self.get_serializer(attachment)

        capture_event(
            "item_uploaded",
            request.user.pk,
            properties={
                "id": attachment.pk,
                "file_name": attachment.file_name,
                "size": attachment.size,
                "mimetype": attachment.content_type,
                # Both subclasses share this action, so without the holder the
                # project and conversation uploads are indistinguishable.
                "holder": self.holder_field,
            },
        )

        return Response(serializer.data, status=status.HTTP_200_OK)

    def _mark_for_scan(self, attachment, content_type, size):
        updated_at = timezone.now()
        updated = models.ChatConversationAttachment.objects.filter(
            pk=attachment.pk, upload_state=AttachmentStatus.PENDING
        ).update(
            upload_state=AttachmentStatus.ANALYZING,
            content_type=content_type,
            size=size,
            updated_at=updated_at,
        )
        if not updated:
            raise ValidationError(
                {"attachment": "This action is only available for items in PENDING state."},
                code="upload-state-not-pending",
            )
        attachment.upload_state = AttachmentStatus.ANALYZING
        attachment.content_type = content_type
        attachment.size = size
        attachment.updated_at = updated_at

    @decorators.action(
        detail=False,
        methods=["post"],
        url_path="backend-upload",
        url_name="backend-upload",
    )
    def backend_upload_attachment(self, request, *args, **kwargs):
        """Handle backend file upload for backend_to_s3 mode."""
        return self._upload_via_backend(request)

    def _upload_via_backend(self, request, create_attachment=None):
        """Transfer and scan a file before offering it to a conversation or project."""
        # pylint: disable=too-many-locals
        self._check_holder_ownership()

        serializer = FileUploadSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)

        file_obj = serializer.validated_data["file"]
        file_name = serializer.validated_data["file_name"]

        key = self._upload_key(file_name)

        try:
            stored_path = default_storage.save(key, file_obj)
            logger.info("attachment_uploaded_to_s3", key=stored_path)
        except Exception:  # pylint: disable=broad-except
            logger.exception(
                "attachment_s3_upload_failed", holder=self.holder_field, holder_id=self._holder_pk
            )
            return Response(
                {"detail": "Failed to upload file to storage"},
                status=status.HTTP_500_INTERNAL_SERVER_ERROR,
            )

        try:
            mime_detector = magic.Magic(mime=True)
            with default_storage.open(stored_path, "rb") as file:
                mimetype = mime_detector.from_buffer(file.read(2048))
                file_size = file.size
            fields = {
                self.holder_id_field: self._holder_pk,
                "uploaded_by": request.user,
                "upload_state": AttachmentStatus.ANALYZING,
                "key": stored_path,
                "file_name": file_name,
                "content_type": mimetype,
                "size": file_size,
            }
            attachment = (create_attachment or self._store_backend_attachment)(fields)
        except Exception:
            _bulk_delete_s3_blobs({stored_path})
            raise

        logger.info(
            "attachment_created",
            attachment_id=attachment.pk,
            holder=self.holder_field,
            holder_id=self._holder_pk,
        )

        try:
            malware_detection.analyse_file(
                stored_path,
                safe_callback=self.malware_callbacks["safe"],
                unknown_callback=self.malware_callbacks["unknown"],
                unsafe_callback=self.malware_callbacks["unsafe"],
                **self._malware_kwargs(),
            )
        except Exception:
            with transaction.atomic():
                failed = (
                    models.ChatConversationAttachment.objects.select_for_update()
                    .filter(pk=attachment.pk, upload_state=AttachmentStatus.ANALYZING)
                    .first()
                )
                if failed is not None:
                    failed.delete()
                    transaction.on_commit(
                        partial(_bulk_delete_s3_blobs, {stored_path}), robust=True
                    )
            raise

        capture_event(
            "item_uploaded_backend",
            request.user.pk,
            properties={
                "id": attachment.pk,
                "file_name": attachment.file_name,
                "size": attachment.size,
                "mimetype": attachment.content_type,
                "mode": settings.FILE_UPLOAD_MODE,
                "holder": self.holder_field,
            },
        )

        serializer = self.get_serializer(attachment)
        return Response(serializer.data, status=status.HTTP_201_CREATED)

    def _store_backend_attachment(self, fields):
        return models.ChatConversationAttachment.objects.create(**fields)


class ChatConversationAttachmentViewSet(BaseAttachmentViewSet):
    """Attachment viewset scoped to a conversation."""

    holder_field = "conversation"
    holder_id_field = "conversation_id"
    holder_pk_kwarg = "conversation_pk"
    holder_model = models.ChatConversation
    malware_callbacks = {
        "safe": "chat.malware_detection.conversation_safe_attachment_callback",
        "unknown": "chat.malware_detection.unknown_attachment_callback",
        "unsafe": "chat.malware_detection.conversation_unsafe_attachment_callback",
    }


class ChatProjectAttachmentViewSet(  # pylint: disable=too-many-ancestors
    mixins.ListModelMixin,
    mixins.DestroyModelMixin,
    BaseAttachmentViewSet,
):
    """Attachment viewset scoped to a project."""

    serializer_class = serializers.ChatProjectAttachmentSerializer
    holder_field = "project"
    holder_id_field = "project_id"
    holder_pk_kwarg = "project_pk"
    holder_model = models.ChatProject
    malware_callbacks = {
        "safe": "chat.malware_detection.project_safe_attachment_callback",
        "unknown": "chat.malware_detection.project_unknown_attachment_callback",
        "unsafe": "chat.malware_detection.project_unsafe_attachment_callback",
    }

    def get_queryset(self):
        """Exclude markdown conversion attachments from listing."""
        return (
            super().get_queryset().filter(Q(conversion_from__isnull=True) | Q(conversion_from=""))
        )

    def _enforce_caps(self, content_type: str | None, replacing=None) -> None:
        """Reject the upload if the project is at the per-type cap.

        Counts ignore hidden markdown companion rows (`conversion_from` set) -
        those are bookkeeping artifacts, not user-uploaded files. The cap a
        request hits is selected by the *claimed* MIME type: lying to bypass
        the image cap would land a non-image stored as `image/*`, which then
        fails the malware scan or LLM-side handling. The cap is anti-overgrowth,
        not security.
        """
        is_image = bool(content_type and content_type.startswith(IMAGE_MIME_PREFIX))
        base_qs = models.ChatConversationAttachment.objects.filter(
            project_id=self._holder_pk
        ).filter(Q(conversion_from__isnull=True) | Q(conversion_from=""))
        if replacing is not None:
            base_qs = base_qs.exclude(pk=replacing).exclude(replaces_id=replacing)

        base_qs = base_qs.exclude(
            replaces__isnull=False,
            upload_state__in=[
                AttachmentStatus.SUSPICIOUS,
                AttachmentStatus.FILE_TOO_LARGE_TO_ANALYZE,
            ],
        )

        if is_image:
            cap = settings.PROJECT_IMAGES_MAX_COUNT
            count = (
                base_qs.filter(content_type__startswith=IMAGE_MIME_PREFIX)
                .exclude(replaces__content_type__startswith=IMAGE_MIME_PREFIX)
                .count()
            )
            if count >= cap:
                raise ValidationError(
                    {
                        "content_type": [
                            _(
                                "This project already has the maximum of %(cap)d images. "
                                "Remove one before uploading another."
                            )
                            % {"cap": cap}
                        ]
                    }
                )
            return

        cap = settings.PROJECT_FILES_MAX_COUNT
        count = (
            base_qs.exclude(content_type__startswith=IMAGE_MIME_PREFIX)
            .filter(
                Q(replaces__isnull=True) | Q(replaces__content_type__startswith=IMAGE_MIME_PREFIX)
            )
            .count()
        )
        if count >= cap:
            raise ValidationError(
                {
                    "content_type": [
                        _(
                            "This project already has the maximum of %(cap)d files. "
                            "Remove one before uploading another."
                        )
                        % {"cap": cap}
                    ]
                }
            )

    def _lock_project(self):
        if (
            not self.holder_model.objects.select_for_update()
            .filter(pk=self._holder_pk, owner=self.request.user)
            .exists()
        ):
            raise Http404

    @transaction.atomic
    def perform_create(self, serializer):
        """Reserve capacity for a presigned upload."""
        self._lock_project()
        self._enforce_caps(serializer.validated_data.get("content_type"))
        super().perform_create(serializer)

    @transaction.atomic
    def _mark_for_scan(self, attachment, content_type, size):
        self._lock_project()
        self._enforce_caps(content_type, replacing=attachment.replaces_id or attachment.pk)
        super()._mark_for_scan(attachment, content_type, size)

    @transaction.atomic
    def _store_backend_attachment(self, fields):
        self._lock_project()
        self._enforce_caps(fields["content_type"])
        return super()._store_backend_attachment(fields)

    @decorators.action(
        detail=False,
        methods=["post"],
        url_path="backend-upload",
        url_name="backend-upload",
    )
    def backend_upload_attachment(self, request, *args, **kwargs):
        """Check capacity before transferring an ordinary upload to storage."""
        self._check_holder_ownership()
        file_obj = request.data.get("file")
        self._enforce_caps(getattr(file_obj, "content_type", None))
        return super().backend_upload_attachment(request, *args, **kwargs)

    @decorators.action(detail=True, methods=["post"], url_path="replace")
    def replace(self, request, *args, **kwargs):
        """Upload a candidate without removing the currently available file."""
        original = self.get_object()
        if "file" in request.data:
            return self._upload_via_backend(
                request, create_attachment=partial(self._stage_replacement, original.pk)
            )

        serializer = self.create_serializer_class(
            data=request.data, context=self.get_serializer_context()
        )
        serializer.is_valid(raise_exception=True)
        attachment = self._stage_replacement(
            original.pk,
            {
                **serializer.validated_data,
                "project_id": self._holder_pk,
                "upload_state": AttachmentStatus.PENDING,
                "key": self._upload_key(serializer.validated_data["file_name"]),
            },
        )
        return Response(
            self.create_serializer_class(attachment, context=self.get_serializer_context()).data,
            status=status.HTTP_201_CREATED,
        )

    @decorators.action(detail=True, methods=["post"], url_path="cancel-replacement")
    @transaction.atomic
    def cancel_replacement(self, request, *args, **kwargs):
        """Cancel a reserved upload only while it has not started scanning."""
        self._lock_project()
        candidate = (
            self.get_queryset()
            .select_for_update()
            .filter(
                pk=self.kwargs[self.lookup_url_kwarg or self.lookup_field],
                replaces__isnull=False,
                upload_state=AttachmentStatus.PENDING,
            )
            .first()
        )
        if candidate is not None:
            delete_project_attachment(candidate)
        return Response(status=status.HTTP_204_NO_CONTENT)

    @transaction.atomic
    def _stage_replacement(self, original_id, fields):
        self._lock_project()
        original = (
            self.get_queryset()
            .select_for_update()
            .filter(pk=original_id, replaces__isnull=True)
            .first()
        )
        if original is None:
            raise Http404
        candidate = self.get_queryset().filter(replaces=original).first()
        if candidate:
            stage_limit = (
                settings.AWS_S3_UPLOAD_POLICY_EXPIRATION
                if candidate.upload_state == AttachmentStatus.PENDING
                else settings.CELERY_TASK_TIME_LIMIT + 60
            )
            still_processing = candidate.upload_state in (
                AttachmentStatus.PENDING,
                AttachmentStatus.ANALYZING,
            )
            if still_processing and candidate.updated_at >= timezone.now() - timedelta(
                seconds=stage_limit
            ):
                raise ValidationError(
                    {"file": "A replacement is still being transferred or scanned."}
                )
            delete_project_attachment(candidate)
        self._enforce_caps(fields["content_type"], replacing=original.pk)
        return models.ChatConversationAttachment.objects.create(replaces=original, **fields)

    @decorators.action(detail=True, methods=["post"], url_path="reindex")
    def reindex(self, request, *args, **kwargs):
        """Re-enqueue RAG indexing for a project attachment whose last attempt failed.

        User-initiated recovery for the terminal FAILED state: resets the row to
        INDEXING and re-runs `index_project_attachment_task`. The task is
        idempotent - a file whose chunks were already stored (`rag_document_id`
        set) is reconciled/healed without re-storing; one that never stored is
        re-parsed and stored. Only FAILED rows are retryable here; a stuck
        INDEXING row is left to separate periodic recovery.
        """
        attachment = self.get_object()

        if attachment.index_state != AttachmentIndexState.FAILED:
            raise ValidationError(
                {"index_state": "Only files whose indexing failed can be re-indexed."},
                code="index-state-not-failed",
            )

        attachment.index_state = AttachmentIndexState.INDEXING
        attachment.processing_error = None
        attachment.save(update_fields=["index_state", "processing_error", "updated_at"])

        index_project_attachment_task.delay(attachment.pk)

        serializer = self.get_serializer(attachment)
        return Response(serializer.data, status=status.HTTP_200_OK)

    @transaction.atomic
    def perform_destroy(self, instance):
        """Remove the attachment and any pending replacement before cleaning storage."""
        self._lock_project()
        locked = self.get_queryset().select_for_update()
        instance = locked.filter(pk=instance.pk).first()
        if instance is None:
            return
        pending_replacement = locked.filter(replaces=instance).first()
        if pending_replacement is not None:
            delete_project_attachment(pending_replacement)
        delete_project_attachment(instance)
