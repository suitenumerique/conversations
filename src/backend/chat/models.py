"""Models for chat conversations."""

import uuid
from datetime import timedelta
from typing import Sequence

from django.conf import settings
from django.contrib.auth import get_user_model
from django.db import models
from django.utils import timezone
from django.utils.translation import gettext_lazy as _

from lasuite.drf.models.choices import PriorityTextChoices

from core.file_upload.enums import AttachmentStatus
from core.models import BaseModel, normalize_email

from chat.ai_sdk_types import UIMessage
from chat.constants import HISTORY_SUMMARY_CLAIM_TTL_SECONDS
from chat.enums import AttachmentIndexState, CollectionIndexState
from chat.fields import NulSafeJSONField, NulSafeSchemaField

User = get_user_model()


class ChatProjectIcon(models.TextChoices):
    """Project icon text choices."""

    FOLDER = "folder", "Folder icon"
    FILE = "file", "File icon"
    PERSO = "perso", "Perso icon"
    GEAR = "gear", "Gear icon"
    MEGAPHONE = "megaphone", "Megaphone icon"
    STAR = "star", "Star icon"
    BOOKMARK = "bookmark", "Bookmark icon"
    CHART = "chart", "Chart icon"
    PHOTO = "photo", "Photo icon"
    EURO = "euro", "Euro icon"
    KEY = "key", "Key icon"
    JUSTICE = "justice", "Justice icon"
    BOOK = "book", "Book icon"
    PUZZLE = "puzzle", "Puzzle icon"
    PALETTE = "palette", "Palette icon"
    TERMINAL = "terminal", "Terminal icon"
    CAR = "car", "Car icon"
    MUSIC = "music", "Music icon"
    CHECKMARK = "checkmark", "Checkmark icon"
    LA_SUITE = "la_suite", "La Suite icon"


class ChatProjectColor(models.TextChoices):
    """Project icon color choices. We keep it generic to ease frontend compatibility."""

    COLOR_1 = "color_1", "Color 1"
    COLOR_2 = "color_2", "Color 2"
    COLOR_3 = "color_3", "Color 3"
    COLOR_4 = "color_4", "Color 4"
    COLOR_5 = "color_5", "Color 5"
    COLOR_6 = "color_6", "Color 6"
    COLOR_7 = "color_7", "Color 7"
    COLOR_8 = "color_8", "Color 8"
    COLOR_9 = "color_9", "Color 9"
    COLOR_10 = "color_10", "Color 10"


class ProjectRoleChoices(PriorityTextChoices):
    """Roles a user can have on a project, from the lowest to the highest."""

    MEMBER = "member", _("Member")  # chats with the project's context
    ADMIN = "admin", _("Admin")  # also edits the project, its files and accesses
    OWNER = "owner", _("Owner")  # also deletes the project and grants ownership


PRIVILEGED_PROJECT_ROLES = (ProjectRoleChoices.ADMIN, ProjectRoleChoices.OWNER)
# Roles each role may grant, and the roles of the accesses it may change or remove.
MANAGEABLE_PROJECT_ROLES = {
    ProjectRoleChoices.ADMIN: [ProjectRoleChoices.MEMBER, ProjectRoleChoices.ADMIN],
    ProjectRoleChoices.OWNER: [
        ProjectRoleChoices.MEMBER,
        ProjectRoleChoices.ADMIN,
        ProjectRoleChoices.OWNER,
    ],
}


class ChatProjectQuerySet(models.QuerySet):
    """Querysets of projects, seen from a user's accesses."""

    def for_user(self, user):
        """Projects `user` has an access to, annotated with their role and the access counts."""
        accesses = ChatProjectAccess.objects.filter(project=models.OuterRef("pk"))

        def count(queryset):
            return models.Subquery(
                queryset.values("project").annotate(count=models.Count("pk")).values("count")
            )

        return self.filter(accesses__user=user).annotate(
            user_role=models.Subquery(accesses.filter(user=user).values("role")[:1]),
            accesses_count=count(accesses),
            owners_count=count(accesses.filter(role=ProjectRoleChoices.OWNER)),
        )


class ChatProject(BaseModel):
    """Model representing a project that groups conversations together.

    Permissions come from `accesses` (see `ChatProjectAccess`), not from `owner`,
    which records who created the project and is cleared when their account is
    deleted (see `chat.signals`).
    """

    owner = models.ForeignKey(
        User,
        related_name="projects",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
    )
    title = models.CharField(
        max_length=100,
        help_text="Title of the chat project",
    )
    icon = models.CharField(max_length=20, choices=ChatProjectIcon, help_text="Project icon")
    color = models.CharField(
        max_length=20, choices=ChatProjectColor, help_text="Project icon color"
    )

    llm_instructions = models.TextField(
        blank=True,
        help_text="Custom user instructions to be sent to the llm",
    )

    collection_id = models.CharField(
        blank=True,
        null=True,
        help_text=(
            "Collection ID for the project, used for RAG document search across project files"
        ),
    )

    objects = ChatProjectQuerySet.as_manager()

    def __str__(self):
        return self.title

    def get_role(self, user):
        """Return the role of `user` on the project, or None without access.

        Uses the `user_role` annotation of `for_user(user)` when present.
        """
        if not user.is_authenticated:
            return None
        try:
            return self.user_role
        except AttributeError:
            return self.accesses.filter(user=user).values_list("role", flat=True).first()

    def get_owners_count(self):
        """Return how many owners the project has.

        Uses the `owners_count` annotation of `for_user(user)` when present.
        """
        try:
            return self.owners_count
        except AttributeError:
            return self.accesses.filter(role=ProjectRoleChoices.OWNER).count()

    def get_abilities(self, user):
        """Return what `user` may do on the project, keyed by view action."""
        role = self.get_role(user)
        is_member = role is not None
        is_admin = role in PRIVILEGED_PROJECT_ROLES
        is_last_owner = role == ProjectRoleChoices.OWNER and self.get_owners_count() <= 1
        return {
            "retrieve": is_member,
            "chat": is_member,
            "update": is_admin,
            "partial_update": is_admin,
            "destroy": role == ProjectRoleChoices.OWNER,
            "attachments_list": is_member,
            "attachments_manage": is_admin,
            "accesses_view": is_admin,
            "accesses_manage": is_admin,
            "leave": is_member and not is_last_owner,
        }


class ChatProjectAccess(BaseModel):
    """A user's role on a project."""

    project = models.ForeignKey(ChatProject, on_delete=models.CASCADE, related_name="accesses")
    user = models.ForeignKey(User, on_delete=models.CASCADE, related_name="project_accesses")
    role = models.CharField(
        max_length=20, choices=ProjectRoleChoices.choices, default=ProjectRoleChoices.MEMBER
    )

    class Meta:  # pylint: disable=missing-class-docstring
        constraints = [
            models.UniqueConstraint(
                fields=["project", "user"], name="unique_project_access_per_user"
            ),
        ]

    def __str__(self):
        return f"{self.user_id} {self.role} on {self.project_id}"

    def get_abilities(self, user):
        """Return what `user` may do on this access.

        Admins manage members and admins, owners manage everyone. Nobody can
        remove or demote the last owner. `set_role_to` lists the roles `user`
        may give this access, its current role excluded.
        """
        manageable = MANAGEABLE_PROJECT_ROLES.get(self.project.get_role(user), [])
        is_last_owner = (
            self.role == ProjectRoleChoices.OWNER and self.project.get_owners_count() <= 1
        )
        can_manage = self.role in manageable and not is_last_owner
        return {
            "destroy": can_manage,
            "update": can_manage,
            "partial_update": can_manage,
            "set_role_to": [role for role in manageable if role != self.role] if can_manage else [],
        }


class ChatProjectInvitationQuerySet(models.QuerySet):
    """Querysets of project invitations."""

    def valid(self):
        """Invitations that can still be accepted."""
        return self.filter(
            created_at__gte=timezone.now()
            - timedelta(seconds=settings.PROJECT_INVITATION_VALIDITY_DURATION)
        )

    def expired(self, for_at_least=timedelta()):
        """Invitations that can no longer be accepted, since `for_at_least` or longer."""
        return self.filter(
            created_at__lt=timezone.now()
            - timedelta(seconds=settings.PROJECT_INVITATION_VALIDITY_DURATION)
            - for_at_least
        )


class ChatProjectInvitation(BaseModel):
    """A role on a project waiting for someone without an account yet.

    Turned into a `ChatProjectAccess` when an account is created with this exact
    email (see `chat.signals`). People who already have an account are given an
    access directly instead.
    """

    email = models.EmailField(_("email address"))
    project = models.ForeignKey(ChatProject, on_delete=models.CASCADE, related_name="invitations")
    role = models.CharField(
        max_length=20, choices=ProjectRoleChoices.choices, default=ProjectRoleChoices.MEMBER
    )
    issuer = models.ForeignKey(
        User,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="project_invitations",
    )

    objects = ChatProjectInvitationQuerySet.as_manager()

    class Meta:  # pylint: disable=missing-class-docstring
        constraints = [
            models.UniqueConstraint(
                fields=["email", "project"], name="unique_project_invitation_per_email"
            ),
        ]

    def __str__(self):
        return f"invitation {self.pk} as {self.role} on {self.project_id}"

    def save(self, *args, **kwargs):
        """Normalize the email, so it matches the account created later."""
        self.email = normalize_email(self.email)
        super().save(*args, **kwargs)

    @property
    def expires_at(self):
        """When the invitation stops being acceptable."""
        return self.created_at + timedelta(seconds=settings.PROJECT_INVITATION_VALIDITY_DURATION)

    @property
    def is_expired(self):
        """Whether the invitation can no longer be accepted."""
        return timezone.now() > self.expires_at

    def get_abilities(self, user):
        """Return what `user` may do on this invitation.

        As for accesses: admins manage member and admin invitations, owners
        manage every invitation. `set_role_to` excludes the current role.
        """
        manageable = MANAGEABLE_PROJECT_ROLES.get(self.project.get_role(user), [])
        can_manage = self.role in manageable
        return {
            "destroy": can_manage,
            "update": can_manage,
            "partial_update": can_manage,
            "set_role_to": [role for role in manageable if role != self.role] if can_manage else [],
        }


class ChatConversation(BaseModel):
    """
    Model representing a chat conversation.

    This model stores the details of a chat conversation:
    - `owner`: The user who owns the conversation.
    - `title`: An optional title for the conversation, provided by frontend,
      the 100 first characters of the first user input message.
    - `pydantic_messages`: A JSON field of PydanticAI messages, used to store conversation history.
    - `messages`: A JSON field of stored messages for the conversation, sent to frontend
       when loading the conversation.
    - `agent_usage`: A JSON field of agent usage statistics for the conversation,
    """

    owner = models.ForeignKey(
        User,
        related_name="conversations",
        on_delete=models.CASCADE,
        null=False,
        blank=False,
    )
    title = models.CharField(
        max_length=100,
        blank=True,
        null=True,
        help_text="Title of the chat conversation",
    )
    title_set_by_user_at = models.DateTimeField(
        blank=True,
        null=True,
        help_text="Timestamp when the user manually set the title. If set, prevent automatic "
        "title generation.",
    )
    pydantic_messages = NulSafeJSONField(
        default=list,
        blank=True,
        help_text="Pydantic messages for the chat conversation, used for history",
    )
    history_summary = models.TextField(
        blank=True,
        default="",
        help_text="Latest generated conversation summary used as system context",
    )
    history_summary_checkpoint = models.PositiveIntegerField(
        default=0,
        help_text="Number of pydantic history messages already compacted into history_summary",
    )
    messages: Sequence[UIMessage] = NulSafeSchemaField(
        schema=list[UIMessage],
        default=list,
        blank=True,
        help_text="Stored messages for the chat conversation, sent to frontend",
    )

    agent_usage = models.JSONField(
        default=dict,
        blank=True,
        help_text="Agent usage for the chat conversation, provided by OpenAI API",
    )

    collection_id = models.CharField(
        blank=True,
        null=True,
        help_text="Collection ID for the conversation, used for RAG document search",
    )

    index_state = models.CharField(
        max_length=20,
        choices=CollectionIndexState.choices(),
        default=CollectionIndexState.UNINDEXED,
        help_text="Current indexing state of this conversation's RAG collection",
    )

    project = models.ForeignKey(
        ChatProject,
        related_name="conversations",
        on_delete=models.SET_NULL,  # explicitly avoid Cascade here
        null=True,
        blank=True,
    )

    model_hrid = models.CharField(
        max_length=100,
        blank=True,
        default="",
        help_text=(
            "HRID of the LLM pinned to this conversation. Set on the first message and"
            " kept for the whole conversation so a recovered main model does not move"
            " ongoing chats. Empty string means 'not yet pinned'."
        ),
    )

    history_summary_claimed_at = models.DateTimeField(
        null=True,
        blank=True,
        help_text="When a worker claimed summary generation; claims expire after "
        "HISTORY_SUMMARY_CLAIM_TTL_SECONDS (dead-worker liveness bound)",
    )

    class Meta:  # pylint: disable=missing-class-docstring
        indexes = [
            models.Index(fields=["owner", "-created_at"]),
            models.Index(fields=["owner", "project"]),
            # Sidebar listing: a user's conversations outside any project, most
            # recently updated first. Without it, the planner walks the global
            # updated_at index below and filters out other users' rows.
            models.Index(
                fields=["owner", "-updated_at"],
                condition=models.Q(project__isnull=True),
                name="chat_conv_owner_noproj_upd_idx",
            ),
            # Global "most recently updated first" listing, used by the admin changelist.
            models.Index(fields=["-updated_at", "-id"]),
            # De-index job: the oldest conversations that still hold a RAG
            # collection. Without it, the planner walks the updated_at index
            # above through every old conversation that has none.
            models.Index(
                fields=["updated_at"],
                condition=models.Q(collection_id__isnull=False),
                name="chat_conv_collection_upd_idx",
            ),
        ]

    def __str__(self):
        return self.title or str(self.pk)

    def claim_history_summarization(self) -> bool:
        """Atomically claim summary generation; True when we now hold the claim.

        Succeeds when unclaimed or when the previous claim exceeded the TTL
        (its worker is provably dead).
        """
        now = timezone.now()
        expiry = now - timedelta(seconds=HISTORY_SUMMARY_CLAIM_TTL_SECONDS)
        updated = (
            type(self)
            .objects.filter(pk=self.pk)
            .filter(
                models.Q(history_summary_claimed_at__isnull=True)
                | models.Q(history_summary_claimed_at__lt=expiry)
            )
            .update(history_summary_claimed_at=now)
        )
        if updated:
            self.history_summary_claimed_at = now
        return bool(updated)

    def release_history_summarization_claim(self) -> None:
        """Release the claim, but only while we still hold it.

        Guards against a stale worker wiping a newer worker's live claim: if
        our claim already expired and another worker reclaimed, the timestamp
        no longer matches ours and the update is a no-op. Mirrors the guarded
        checkpoint write in `persist_history_summary`.
        """
        type(self).objects.filter(
            pk=self.pk, history_summary_claimed_at=self.history_summary_claimed_at
        ).update(history_summary_claimed_at=None)
        self.history_summary_claimed_at = None

    @property
    def history_summarization_claim_is_live(self) -> bool:
        """True while a claim exists and its worker may still be alive."""
        claimed_at = self.history_summary_claimed_at
        if claimed_at is None:
            return False
        return claimed_at > timezone.now() - timedelta(seconds=HISTORY_SUMMARY_CLAIM_TTL_SECONDS)

    def persist_history_summary(self, summary: str, checkpoint: int) -> bool:
        """Persist a generated summary only if it advances the checkpoint.

        Messages are append-only, so a larger checkpoint is always the newer
        result; late or duplicate completions are rejected.
        """
        updated = (
            type(self)
            .objects.filter(pk=self.pk, history_summary_checkpoint__lt=checkpoint)
            .update(
                history_summary=summary,
                history_summary_checkpoint=checkpoint,
                updated_at=timezone.now(),
            )
        )
        if updated:
            self.history_summary = summary
            self.history_summary_checkpoint = checkpoint
        return bool(updated)


class ChatStreamChunk(BaseModel):
    """A piece of an answer, written while it is being generated.

    A turn only reaches `ChatConversation.messages` when it ends, and it can
    fail to end: the client goes away, the generator is closed where it stands,
    and nothing gets the chance to write. So the turn appends what it produces
    as it produces it, here, where losing the request cannot take it back.

    Rows are transient by design. A turn that ends folds its chunks into the
    message it was building and deletes them in the same transaction; a turn
    that never ends leaves them, and they are what the conversation shows in
    place of the answer until the next turn folds them for real.

    Two kinds of row, told apart by `parts`:

    - text: another `text` delta, which is almost all of them.
    - structure: a `parts` snapshot of the response so far, written when a tool
      call or its result lands. Rare, and the only way an interrupted turn can
      show what it was doing rather than only what it had said.
    """

    conversation = models.ForeignKey(
        ChatConversation,
        related_name="stream_chunks",
        on_delete=models.CASCADE,
        help_text="Conversation whose current turn produced this chunk",
    )
    run_id = models.UUIDField(
        default=uuid.uuid4,
        editable=False,
        help_text=(
            "The turn that wrote this chunk. Everything is scoped to it rather than to the "
            "conversation, so two turns running at once - two tabs on the same conversation - "
            "cannot fold, overwrite or delete each other's trail."
        ),
    )
    message_id = models.CharField(
        max_length=255,
        blank=True,
        default="",
        help_text=(
            "Id of the assistant message being streamed, as announced to the client in the "
            "`start` frame, so the folded message is the one the client is already holding. "
            "Blank on the chunk holding the question, which is written before there is an "
            "answer for the id to belong to."
        ),
    )
    seq = models.PositiveIntegerField(
        help_text="Position of this chunk in the turn, starting at 0",
    )
    question_in_messages = models.BooleanField(
        default=False,
        help_text=(
            "True when this turn's question was written to `messages` before the turn began, "
            "which the image-skip path does so the `skipped` markers survive. The snapshot "
            "still carries the request, because the model history needs it, but a reader must "
            "not show the question twice."
        ),
    )
    text = models.TextField(
        blank=True,
        default="",
        help_text="Text produced since the previous chunk",
    )
    parts = NulSafeJSONField(
        null=True,
        blank=True,
        help_text=(
            "Snapshot of the turn's messages at this point, written instead of `text` when the "
            "turn's structure changes (a tool call, a tool result). Null on a text chunk."
        ),
    )

    class Meta:
        db_table = "chat_stream_chunk"
        verbose_name = "chat stream chunk"
        verbose_name_plural = "chat stream chunks"
        ordering = ["seq"]
        indexes = [
            models.Index(fields=["conversation", "run_id", "seq"]),
        ]
        constraints = [
            models.UniqueConstraint(
                fields=["conversation", "run_id", "seq"], name="unique_stream_chunk_seq"
            ),
        ]

    def __str__(self):
        return f"{self.conversation_id} run {self.run_id} #{self.seq}"


class ChatConversationAttachment(BaseModel):
    """
    Model representing a file attachment.

    An attachment belongs to exactly one of: a conversation or a project.
    - Conversation attachments are scoped to a single chat.
    - Project attachments are shared across all conversations in that project.
    """

    conversation = models.ForeignKey(
        ChatConversation,
        related_name="attachments",
        on_delete=models.CASCADE,
        null=True,
        blank=True,
    )
    project = models.ForeignKey(
        ChatProject,
        related_name="attachments",
        on_delete=models.CASCADE,
        null=True,
        blank=True,
    )
    uploaded_by = models.ForeignKey(
        User,
        related_name="uploaded_attachments",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        help_text="User who uploaded the attachment; empty once their account is deleted",
    )
    upload_state = models.CharField(
        max_length=40,
        choices=AttachmentStatus.choices,
        default=AttachmentStatus.PENDING,
    )
    key = models.CharField(
        blank=False,
        null=False,
        help_text="File path of the attachment in the object storage",
    )
    file_name = models.CharField(
        blank=False,
        null=False,
        help_text="Original name of the attachment file",
    )
    content_type = models.CharField(
        max_length=100,
        blank=False,
        null=False,
        help_text="MIME type of the attachment file",
    )
    size = models.PositiveBigIntegerField(null=True, blank=True)
    content_hash = models.CharField(
        max_length=64,
        blank=True,
        default="",
        help_text="SHA-256 of the uploaded bytes, to detect duplicate project files",
    )

    conversion_from = models.CharField(
        blank=True,
        null=True,
        help_text="Original file key if the Markdown from another file",
    )
    rag_document_id = models.CharField(
        blank=True,
        null=True,
        help_text=(
            "Per-document id returned by the RAG backend at indexing time, "
            "used to remove the document from its collection on attachment delete"
        ),
    )

    # `is_indexed` and `index_state` overlap: `is_indexed=True` is exactly
    # `index_state == INDEXED`. They coexist for historical reasons and split by
    # owner. Conversation attachments use the older boolean `is_indexed` (it
    # cannot express INDEXING/FAILED, which the conversation flow does not need).
    # Project attachments use `index_state`, whose intermediate/failure states
    # drive the upload UI. The project flow keeps both in sync so the 0009
    # backfill invariant (rag_document_id present => is_indexed=True) holds.
    # End state: migrate conversation callers onto `index_state` and drop this.
    is_indexed = models.BooleanField(
        default=False,
        help_text="Whether this attachment has been indexed in the RAG backend",
    )

    index_state = models.CharField(
        max_length=20,
        choices=AttachmentIndexState.choices(),
        default=AttachmentIndexState.NOT_INDEXED,
        help_text="Per-attachment RAG indexing lifecycle (set by the project indexing task)",
    )
    processing_error = models.TextField(
        blank=True,
        null=True,
        help_text="Human-readable reason the last indexing attempt failed, if any",
    )
    docs_document_id = models.UUIDField(
        blank=True,
        null=True,
        help_text="Id of the Docs document this attachment is a snapshot of, if any",
    )
    replaces = models.ForeignKey(
        "self",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="replaced_by",
        help_text="Project file this upload replaces: deleted once this one is usable",
    )

    class Meta:  # pylint: disable=missing-class-docstring
        constraints = [
            models.CheckConstraint(
                name="attachment_owner_exactly_one",
                condition=(
                    models.Q(conversation__isnull=False, project__isnull=True)
                    | models.Q(conversation__isnull=True, project__isnull=False)
                ),
            ),
        ]


class ModelHealth(models.Model):
    """Append-only health status record fetched from an external provider."""

    class Status(models.TextChoices):  # pylint: disable=missing-class-docstring
        GREEN = "green"
        YELLOW = "yellow"
        RED = "red"

    provider = models.CharField(max_length=50)
    model_id = models.CharField(max_length=255)
    status = models.CharField(max_length=10, choices=Status.choices)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:  # pylint: disable=missing-class-docstring
        indexes = [models.Index(fields=["provider", "model_id", "-updated_at"])]
        ordering = ["-updated_at"]

    def __str__(self):
        return f"{self.provider}/{self.model_id}: {self.status}"
