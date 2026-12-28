"""Attachment viewsets scoped to chat conversations and projects."""

import hashlib
from uuid import UUID, uuid4

from django.conf import settings
from django.core.files.storage import default_storage
from django.db import transaction
from django.db.models import Q
from django.http import Http404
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
from chat.permissions import NestedProjectPermission
from chat.services.project_attachments import delete_project_attachment
from chat.services.storage import bulk_delete_s3_blobs
from chat.tasks import index_project_attachment_task

logger = structlog.get_logger(__name__)

# Bytes read to detect the MIME type, then per read while hashing
MIME_SNIFF_SIZE = 2048
HASH_CHUNK_SIZE = 1024 * 1024


def inspect_stored_file(key, with_hash):
    """Return the MIME type, size and, when asked, the SHA-256 of a stored file.

    The head read for the MIME type also starts the hash, so the file is
    read once.
    """
    digest = hashlib.sha256() if with_hash else None
    with default_storage.open(key, "rb") as file:
        head = file.read(MIME_SNIFF_SIZE)
        size = file.size
        if digest is not None:
            digest.update(head)
            for chunk in iter(lambda: file.read(HASH_CHUNK_SIZE), b""):
                digest.update(chunk)
    mimetype = magic.Magic(mime=True).from_buffer(head)
    return mimetype, size, digest.hexdigest() if digest is not None else ""


def upload_not_pending_error():
    """The error of the actions that only apply to an upload still on its way."""
    return ValidationError(
        {"attachment": "This action is only available for items in PENDING state."},
        code="upload-state-not-pending",
    )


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
    - holder_user_lookup: lookup from the holder to the users allowed on it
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
    holder_user_lookup = "owner"
    malware_callbacks: dict  # {"safe": "...", "unknown": "...", "unsafe": "..."}
    hash_uploads = False  # store `content_hash`, to detect duplicates

    @property
    def _holder_pk(self):
        return self.kwargs[self.holder_pk_kwarg]

    def _check_holder_ownership(self):
        """Assert the current user is allowed on the holder, or raise 404."""
        if not self.holder_model.objects.filter(
            pk=self._holder_pk,
            **{self.holder_user_lookup: self.request.user},
        ).exists():
            raise Http404

    def _malware_kwargs(self):
        """Extra kwargs forwarded to malware_detection.analyse_file callbacks."""
        return {self.holder_id_field: self._holder_pk}

    def _create_fields(self):
        """Extra fields of the attachments this viewset creates."""
        return {}

    def _create_attachment(self, **fields):
        """Create the attachment of a file already stored."""
        return models.ChatConversationAttachment.objects.create(**fields)

    def get_queryset(self):
        """Return attachments scoped to a holder the current user is allowed on."""
        return (
            self.queryset.filter(
                **{
                    self.holder_id_field: self._holder_pk,
                    f"{self.holder_field}__{self.holder_user_lookup}": self.request.user,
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

    def perform_create(self, serializer):
        """Create a PENDING attachment record for the holder."""
        self._check_holder_ownership()

        file_name = serializer.validated_data["file_name"]
        extension = file_name.rpartition(".")[-1] if "." in file_name else None

        file_id = uuid4()
        ext_suffix = f".{extension}" if extension else ""
        key = f"{self._holder_pk!s}/{AttachmentMixin.ATTACHMENTS_FOLDER:s}/{file_id!s}{ext_suffix}"

        serializer.save(
            **{self.holder_id_field: self._holder_pk},
            **self._create_fields(),
            uploaded_by=self.request.user,
            upload_state=enums.AttachmentStatus.PENDING,
            key=key,
        )

    @decorators.action(detail=True, methods=["post"], url_path="upload-ended")
    def upload_ended(self, request, *args, **kwargs):
        """Start malware analysis after a successful upload."""
        attachment = self.get_object()

        if attachment.upload_state != AttachmentStatus.PENDING:
            raise upload_not_pending_error()

        mimetype, size, content_hash = inspect_stored_file(attachment.key, self.hash_uploads)
        # libmagic cannot tell most CSV files from plain text: trust the .csv name.
        mimetype = resolve_csv_content_type(attachment.file_name, mimetype)

        # Only if still pending: the upload may have been cancelled meanwhile
        updated = models.ChatConversationAttachment.objects.filter(
            pk=attachment.pk, upload_state=AttachmentStatus.PENDING
        ).update(
            upload_state=AttachmentStatus.ANALYZING,
            content_type=mimetype,
            size=size,
            content_hash=content_hash,
        )
        if not updated:
            raise upload_not_pending_error()
        attachment.refresh_from_db()

        malware_detection.analyse_file(
            attachment.key,
            safe_callback=self.malware_callbacks["safe"],
            unknown_callback=self.malware_callbacks["unknown"],
            unsafe_callback=self.malware_callbacks["unsafe"],
            **self._malware_kwargs(),
        )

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

    @decorators.action(
        detail=False,
        methods=["post"],
        url_path="backend-upload",
        url_name="backend-upload",
    )
    def backend_upload_attachment(self, request, *args, **kwargs):
        """Handle backend file upload for backend_to_s3 mode."""
        # pylint: disable=too-many-locals
        self._check_holder_ownership()

        serializer = FileUploadSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)

        file_obj = serializer.validated_data["file"]
        file_name = serializer.validated_data["file_name"]

        file_id = uuid4()
        extension = file_name.rpartition(".")[-1] if "." in file_name else None
        ext_suffix = f".{extension}" if extension else ""
        key = f"{self._holder_pk!s}/{AttachmentMixin.ATTACHMENTS_FOLDER}/{file_id!s}{ext_suffix}"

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

        mimetype, file_size, content_hash = inspect_stored_file(key, self.hash_uploads)

        attachment = self._create_attachment(
            **{self.holder_id_field: self._holder_pk},
            **self._create_fields(),
            uploaded_by=request.user,
            upload_state=AttachmentStatus.ANALYZING,
            key=key,
            file_name=file_name,
            content_type=mimetype,
            size=file_size,
            content_hash=content_hash,
        )

        logger.info(
            "attachment_created",
            attachment_id=attachment.pk,
            holder=self.holder_field,
            holder_id=self._holder_pk,
        )

        malware_detection.analyse_file(
            key,
            safe_callback=self.malware_callbacks["safe"],
            unknown_callback=self.malware_callbacks["unknown"],
            unsafe_callback=self.malware_callbacks["unsafe"],
            **self._malware_kwargs(),
        )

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
    """Attachment viewset scoped to a project.

    Every role lists the files; only admins and owners change them.
    """

    permission_classes = [NestedProjectPermission]
    project_abilities = {
        "list": "attachments_list",
        "retrieve": "attachments_list",
        "default": "attachments_manage",
    }
    holder_field = "project"
    holder_id_field = "project_id"
    holder_pk_kwarg = "project_pk"
    holder_model = models.ChatProject
    holder_user_lookup = "accesses__user"
    hash_uploads = True
    replaced = None  # the file an upload replaces, set by the upload actions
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

    def _replaced_attachment(self):
        """Return the project file named by the upload's `replaces` field, or None.

        Raise a 400 when it names no listed file of the project.
        """
        replaces = self.request.data.get("replaces")
        if not replaces:
            return None
        try:
            replaced = self.get_queryset().filter(pk=UUID(str(replaces))).first()
        except ValueError:
            replaced = None
        if replaced is None:
            raise ValidationError({"replaces": [_("Unknown file.")]})
        return replaced

    def _create_fields(self):
        """Link the new attachment to the file it replaces, if any."""
        return {"replaces": self.replaced}

    def _lock_replaced(self):
        """Keep the replaced file from being deleted before the new one links to it.

        To be called in a transaction. Raise a 400 when it is already gone, e.g.
        because another replacement finished.
        """
        if self.replaced is None:
            return
        locked = models.ChatConversationAttachment.objects.select_for_update()
        if locked.filter(pk=self.replaced.pk).first() is None:
            raise ValidationError({"replaces": [_("Unknown file.")]})

    def _create_attachment(self, **fields):
        """Drop the stored file when the one it replaces went during the upload."""
        try:
            with transaction.atomic():
                self._lock_replaced()
                return super()._create_attachment(**fields)
        except ValidationError:
            bulk_delete_s3_blobs([fields["key"]])
            raise

    def _enforce_caps(self, content_type: str | None) -> None:
        """Reject the upload if the project is at the per-type cap.

        Counts ignore hidden markdown companion rows (`conversion_from` set) -
        those are bookkeeping artifacts, not user-uploaded files. The cap a
        request hits is selected by the *claimed* MIME type: lying to bypass
        the image cap would land a non-image stored as `image/*`, which then
        fails the malware scan or LLM-side handling. The cap is anti-overgrowth,
        not security.

        The file a replacement replaces does not count when it is of the same
        kind: it goes away once the replacement is usable. This holds for this
        upload and for the replacements still on their way.
        """
        is_image = bool(content_type and content_type.startswith(IMAGE_MIME_PREFIX))
        base_qs = models.ChatConversationAttachment.objects.filter(
            project_id=self._holder_pk
        ).filter(Q(conversion_from__isnull=True) | Q(conversion_from=""))
        is_image_q = Q(content_type__startswith=IMAGE_MIME_PREFIX)
        same_kind_qs = base_qs.filter(is_image_q if is_image else ~is_image_q)
        being_replaced = same_kind_qs.filter(
            replaces__isnull=False,
            upload_state__in=[
                AttachmentStatus.PENDING,
                AttachmentStatus.ANALYZING,
                AttachmentStatus.READY,
            ],
        ).exclude(index_state=AttachmentIndexState.FAILED)
        counted_qs = same_kind_qs.exclude(pk__in=being_replaced.values("replaces"))
        if self.replaced is not None:
            counted_qs = counted_qs.exclude(pk=self.replaced.pk)
        count = counted_qs.count()

        if is_image:
            cap = settings.PROJECT_IMAGES_MAX_COUNT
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

    def perform_create(self, serializer):
        """Override to enforce per-project file/image caps before record creation."""
        self.replaced = self._replaced_attachment()
        self._enforce_caps(serializer.validated_data.get("content_type"))
        with transaction.atomic():
            self._lock_replaced()
            super().perform_create(serializer)

    @decorators.action(
        detail=False,
        methods=["post"],
        url_path="backend-upload",
        url_name="backend-upload",
    )
    def backend_upload_attachment(self, request, *args, **kwargs):
        """Enforce caps before the (potentially expensive) S3 upload."""
        self._check_holder_ownership()
        # Peek at the multipart file's claimed type before the base view runs S3.
        file_obj = request.data.get("file")
        claimed_type = getattr(file_obj, "content_type", None) if file_obj else None
        self.replaced = self._replaced_attachment()
        self._enforce_caps(claimed_type)
        return super().backend_upload_attachment(request, *args, **kwargs)

    @decorators.action(detail=True, methods=["post"], url_path="cancel-upload")
    def cancel_upload(self, request, *args, **kwargs):
        """Delete a file whose upload failed, unless the upload was accepted after all.

        A client that lost the answer of `upload-ended` cannot tell. Once accepted,
        the file may already have replaced another one, so it must stay.
        """
        attachment = self.get_object()
        with transaction.atomic():
            # The lock makes `upload-ended` wait, then find the file gone
            pending = (
                models.ChatConversationAttachment.objects.select_for_update()
                .filter(pk=attachment.pk, upload_state=AttachmentStatus.PENDING)
                .first()
            )
            if pending is None:
                raise upload_not_pending_error()
            delete_project_attachment(pending)
        return Response(status=status.HTTP_204_NO_CONTENT)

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

    def perform_destroy(self, instance):
        """Delete the attachment, its companion markdown row, S3 blob, and RAG document."""
        delete_project_attachment(instance)
