"""Models for chat conversations."""

import uuid
from datetime import timedelta
from typing import Sequence

from django.contrib.auth import get_user_model
from django.db import models
from django.utils import timezone

from core.file_upload.enums import AttachmentStatus
from core.models import BaseModel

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


class ChatProject(BaseModel):
    """Model representing a project that groups conversations together."""

    owner = models.ForeignKey(
        User,
        related_name="projects",
        on_delete=models.CASCADE,
        null=False,
        blank=False,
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

    def __str__(self):
        return self.title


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
        on_delete=models.PROTECT,
        null=False,
        blank=False,
        help_text="User who uploaded the attachment",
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


class DocsImport(BaseModel):
    """Sub-pages of a pasted Docs document brought into a conversation.

    Filled from the selection panel, "All sub-pages" or the assistant's proposal,
    then processed by a Celery task that crawls and snapshots each item.
    """

    class Mode(models.TextChoices):
        """How the sub-pages to import are chosen."""

        ALL = "all", "All sub-pages"
        EXPLICIT = "explicit", "Explicit selection"

    class Status(models.TextChoices):
        """Lifecycle of an import."""

        PROPOSED = "proposed", "Proposed"
        SUPERSEDED = "superseded", "Superseded"
        RUNNING = "running", "Running"
        DONE = "done", "Done"

    conversation = models.ForeignKey(
        ChatConversation,
        related_name="docs_imports",
        on_delete=models.CASCADE,
    )
    created_by = models.ForeignKey(
        User,
        related_name="docs_imports",
        on_delete=models.CASCADE,
    )
    root_docs_id = models.UUIDField(help_text="Id of the pasted Docs document")
    root_title = models.CharField(max_length=255, blank=True)
    mode = models.CharField(max_length=16, choices=Mode.choices)
    selection = models.JSONField(
        default=list,
        blank=True,
        help_text='Explicit selection: [{"docs_id": "<uuid>", "subtree": true}]',
    )
    limits = models.JSONField(
        default=dict,
        blank=True,
        help_text="Snapshot of DocsSubpagesSettings.as_limits() when the import started",
    )
    status = models.CharField(max_length=16, choices=Status.choices, default=Status.PROPOSED)
    proposed_at_turn = models.PositiveIntegerField(
        null=True,
        blank=True,
        help_text="User turn on which the assistant proposed this import (consent guard)",
    )
    proposed_in_run_id = models.UUIDField(
        null=True,
        blank=True,
        help_text="Run in which the assistant proposed this import (consent guard)",
    )
    expires_at = models.DateTimeField(
        null=True,
        blank=True,
        help_text="After this date, a proposal can no longer be confirmed",
    )

    class Meta:  # pylint: disable=missing-class-docstring
        indexes = [
            models.Index(fields=["conversation", "root_docs_id", "status"]),
        ]

    def __str__(self):
        return f"{self.root_title or self.root_docs_id} ({self.status})"


class DocsImportItemManager(models.Manager):
    """Creates import items without failing on a page the import already has."""

    def add_items(self, docs_import, items):
        """Add items to an import, ignoring pages it already holds.

        A page reached twice (pasted directly and inside a subtree, or listed twice)
        keeps its first item. Returns the import's items for the given pages, the
        ones already there included, in position order.
        """
        items = list(items)
        for item in items:
            item.docs_import = docs_import
            # bulk_create skips save(): validate the fields, the database
            # resolves duplicates through the unique constraint.
            item.full_clean(validate_unique=False, validate_constraints=False)
        self.bulk_create(items, ignore_conflicts=True)
        return list(
            self.filter(
                docs_import=docs_import,
                docs_document_id__in=[item.docs_document_id for item in items],
            )
        )


class DocsImportItem(BaseModel):
    """One Docs sub-page of an import, and where it stands."""

    class ItemState(models.TextChoices):
        """Processing state of a sub-page; see TERMINAL_ITEM_STATES."""

        PROPOSED = "proposed", "Proposed"
        SELECTED = "selected", "Selected"
        FETCHING = "fetching", "Fetching"
        INDEXING = "indexing", "Indexing"
        READY = "ready", "Ready"
        FAILED_UNAVAILABLE = "failed_unavailable", "Docs unavailable"
        FAILED_UNAUTHENTICATED = "failed_unauthenticated", "Docs session expired"
        FORBIDDEN = "forbidden", "Access denied"
        NOT_FOUND = "not_found", "Not found"
        TOO_LARGE = "too_large", "Too large"
        EMPTY = "empty", "Empty"
        SKIPPED = "skipped", "Skipped"

    docs_import = models.ForeignKey(
        DocsImport,
        related_name="items",
        on_delete=models.CASCADE,
    )
    docs_document_id = models.UUIDField()
    parent_docs_id = models.UUIDField(null=True, blank=True)
    depth = models.PositiveSmallIntegerField(help_text="Level below the pasted document")
    position = models.PositiveIntegerField(help_text="Breadth-first order in the Docs tree")
    title = models.CharField(max_length=255, blank=True)
    state = models.CharField(max_length=32, choices=ItemState.choices, default=ItemState.SELECTED)
    failure_reason = models.CharField(max_length=64, blank=True)
    docs_updated_at = models.DateTimeField(null=True, blank=True)
    attachment = models.ForeignKey(
        ChatConversationAttachment,
        related_name="docs_import_items",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        help_text="Snapshot of the sub-page, once fetched",
    )

    objects = DocsImportItemManager()

    class Meta:  # pylint: disable=missing-class-docstring
        ordering = ("position",)
        constraints = [
            models.UniqueConstraint(
                fields=["docs_import", "docs_document_id"],
                name="docs_import_item_unique_document",
            ),
        ]

    def __str__(self):
        return f"{self.title or self.docs_document_id} ({self.state})"


_ItemState = DocsImportItem.ItemState
LOADING_ITEM_STATES = frozenset(
    {_ItemState.PROPOSED, _ItemState.SELECTED, _ItemState.FETCHING, _ItemState.INDEXING}
)
TERMINAL_ITEM_STATES = frozenset(_ItemState) - LOADING_ITEM_STATES
FAILED_ITEM_STATES = frozenset({_ItemState.FAILED_UNAVAILABLE, _ItemState.FAILED_UNAUTHENTICATED})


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
