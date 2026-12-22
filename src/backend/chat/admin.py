"""Admin classes and registrations for chat application."""

from django.contrib import admin
from django.core.exceptions import ValidationError
from django.db.models import (
    BigIntegerField,
    Count,
    Exists,
    F,
    Func,
    IntegerField,
    OuterRef,
    Subquery,
    Value,
)
from django.db.models.functions import Coalesce, Length
from django.forms.models import BaseInlineFormSet
from django.template.defaultfilters import filesizeformat

from . import models
from .model_health import set_model_health
from .services.project_accesses import cancel_invitations_beyond_role


def _stored_size(field_name):
    """
    Bytes this column occupies on disk, as stored.

    `pg_column_size` reads the size out of the tuple (or, for an out-of-line value, out
    of its TOAST pointer) instead of fetching and decompressing the value, so it stays
    cheap on the very rows we are looking for. The counterpart is that it reports the
    *compressed* size: JSON text compresses several times over, so the number is a
    ranking signal, not the payload size an API response would carry.
    """
    return Coalesce(
        Func(F(field_name), function="pg_column_size", output_field=BigIntegerField()),
        Value(0),
    )


class ChatConversationAttachmentInline(admin.TabularInline):
    """
    Files attached to a conversation, listed on the conversation change page.

    Read-only on purpose: an attachment also owns an object in the storage bucket and,
    once indexed, a document in the RAG collection. That cleanup lives in the API
    viewset's `perform_destroy`, not in a model signal, so adding or deleting rows here
    would leave the bucket and the collection out of sync with the database.
    """

    model = models.ChatConversationAttachment
    extra = 0
    can_delete = False
    show_change_link = True
    fields = (
        "file_name",
        "content_type",
        "size",
        "upload_state",
        # `is_indexed`, not `index_state`: only the project flow writes
        # `index_state`, so on a conversation attachment it is always left at its
        # default and would report every row here as not indexed.
        "is_indexed",
        "rag_document_id",
        "conversion_from",
        "processing_error",
        "uploaded_by",
        "created_at",
    )
    readonly_fields = fields

    def get_queryset(self, request):
        """`uploaded_by` is rendered on every row, so fetch it in the same query."""
        return super().get_queryset(request).select_related("uploaded_by")

    def has_add_permission(self, request, obj=None):
        return False

    def has_change_permission(self, request, obj=None):
        return False


class ChatStreamChunkInline(admin.TabularInline):
    """
    What a turn has appended so far, listed on the conversation change page.

    Normally empty: a turn that ends folds its chunks into the conversation and drops
    them in the same transaction. Rows here mean either a turn is streaming right now,
    or one was cut short and no later turn has folded it in yet.

    Read-only for the same kind of reason as the attachments above: these rows are a
    running turn's only copy of its answer, and editing or removing them under it would
    corrupt what the next read folds into the conversation.
    """

    model = models.ChatStreamChunk
    extra = 0
    can_delete = False
    # The model orders by `seq` alone, which interleaves the rows of two turns streaming
    # into the same conversation. Grouping by turn needs the timestamp first, the way
    # `stream_chunks.trails` does it.
    ordering = ("created_at", "seq")
    fields = (
        "run_id",
        "seq",
        "content",
        "message_id",
        "question_in_messages",
        "created_at",
    )
    readonly_fields = fields

    def get_queryset(self, request):
        """
        Say what each row holds without reading what it holds.

        A snapshot carries the whole turn as JSON, and an interrupted answer can leave
        hundreds of rows behind, so the two payload columns stay out of the query and
        their sizes are computed in the database instead.
        """
        return (
            super()
            .get_queryset(request)
            .annotate(
                snapshot_messages=Func(
                    F("parts"), function="jsonb_array_length", output_field=IntegerField()
                ),
                text_chars=Length("text"),
            )
            .defer("parts", "text")
        )

    @admin.display(description="Content")
    def content(self, obj):
        """Which of the three kinds of row this is, and how much of the turn it carries."""
        if obj.snapshot_messages is not None:
            return f"snapshot of {obj.snapshot_messages} message(s)"
        if obj.text_chars:
            return f"{obj.text_chars} characters of text"
        return "keepalive beat"

    def has_add_permission(self, request, obj=None):
        return False

    def has_change_permission(self, request, obj=None):
        return False


@admin.register(models.ChatConversation)
class ChatConversationAdmin(admin.ModelAdmin):
    """Admin class for the ChatConversation model"""

    search_fields = ("id", "title", "owner__email", "owner__sub", "project__title")
    ordering = ("-updated_at",)
    # Sized for bulk selection: the page costs ~0.25ms of template rendering per row
    # and a flat 2 queries, since the blobs are deferred and the COUNT(*) is off below.
    # 200 keeps the render under ~75ms while quadrupling how many rows can be deleted
    # in one pass; beyond that the browser, not the backend, becomes the bottleneck.
    list_per_page = 200
    # Skip the extra unfiltered COUNT(*) over the whole table on every changelist load.
    show_full_result_count = False

    autocomplete_fields = ("owner", "project")
    list_select_related = ("owner", "project")
    list_filter = (
        ("created_at", admin.DateFieldListFilter),
        ("project", admin.EmptyFieldListFilter),
        ("collection_id", admin.EmptyFieldListFilter),
    )

    list_display = (
        "id",
        "title",
        "owner",
        "project",
        "has_files",
        "stored_size",
        "collection_id",
        "created_at",
        "updated_at",
    )
    inlines = (ChatConversationAttachmentInline, ChatStreamChunkInline)

    def get_queryset(self, request):
        """
        Leave the large text payloads out of the query.

        A conversation carries its whole message history in `messages`
        and `pydantic_messages`, plus its generated recap in
        `history_summary`. Selecting them means reading (and, for `messages`,
        running Pydantic validation on) megabytes of JSON per page while the
        changelist displays none of it. The change form still loads them lazily,
        one query per field, for the single object it edits.

        `has_files` is an EXISTS subquery rather than a COUNT join: a
        `Count("attachments")` would need a GROUP BY over the whole table before the
        page's LIMIT could apply, while EXISTS is evaluated per returned row against
        the attachment foreign key index.

        `stored_size` sums the deferred columns without selecting them, so heavy
        conversations can be sorted to the top of the page they are hiding in.
        """
        return (
            super()
            .get_queryset(request)
            .defer(
                "pydantic_messages",
                "messages",
                "agent_usage",
                "history_summary",
            )
            .annotate(
                has_files=Exists(
                    models.ChatConversationAttachment.objects.filter(conversation=OuterRef("pk"))
                ),
                stored_size=(
                    _stored_size("messages")
                    + _stored_size("pydantic_messages")
                    + _stored_size("agent_usage")
                    + _stored_size("history_summary")
                ),
            )
        )

    @admin.display(description="Files", boolean=True)
    def has_files(self, obj):
        """Whether the conversation has attachments, without opening it."""
        return obj.has_files

    @admin.display(description="Stored size", ordering="stored_size")
    def stored_size(self, obj):
        """Compressed weight of the conversation payloads, sortable to find the outliers."""
        return filesizeformat(obj.stored_size)


@admin.register(models.ChatConversationAttachment)
class ChatConversationAttachmentAdmin(admin.ModelAdmin):
    """Admin class for the ChatConversationAttachment model"""

    search_fields = (
        "id",
        "conversation__id",
        "project__id",
        "file_name",
        "key",
        "rag_document_id",
        "uploaded_by__email",
    )
    ordering = ("-created_at",)
    date_hierarchy = "created_at"
    list_per_page = 50
    show_full_result_count = False
    readonly_fields = ("content_type", "upload_state", "size")
    list_display = (
        "id",
        "file_name",
        "scope",
        "content_type",
        "upload_state",
        "size",
        "conversation",
        "project",
        "uploaded_by",
        "rag_document_id",
        "conversion_from",
        "created_at",
        "updated_at",
    )
    autocomplete_fields = ("conversation", "project", "uploaded_by")
    list_filter = (
        "content_type",
        ("rag_document_id", admin.EmptyFieldListFilter),
        ("conversion_from", admin.EmptyFieldListFilter),
    )
    list_select_related = (
        "conversation",
        "project",
        "uploaded_by",
    )

    @admin.display(description="Scope")
    def scope(self, obj):
        """Show whether the attachment is owned by a conversation or a project."""
        if obj.conversation_id:
            return "conversation"
        if obj.project_id:
            return "project"
        return "-"


@admin.register(models.ModelHealth)
class ModelHealthAdmin(admin.ModelAdmin):
    """Read-only admin showing the latest health status per (provider, model)."""

    list_display = ("provider", "model_id", "status", "created_at", "updated_at")
    list_filter = ("provider", "status")
    readonly_fields = ("provider", "model_id", "created_at", "updated_at")

    def get_queryset(self, request):
        latest_id = (
            models.ModelHealth.objects.filter(
                provider=OuterRef("provider"), model_id=OuterRef("model_id")
            )
            .order_by("-updated_at")
            .values("id")[:1]
        )
        return super().get_queryset(request).filter(id=Subquery(latest_id))

    def has_add_permission(self, request):
        return False

    def has_delete_permission(self, request, obj=None):
        return False

    def save_model(self, request, obj, form, change):
        """Persist the record and mirror the new status into the cache that readers use."""
        super().save_model(request, obj, form, change)
        set_model_health(obj.provider, obj.model_id, obj.status)


class ChatProjectAccessFormSet(BaseInlineFormSet):
    """Refuse role changes that leave the project's existing accesses without an owner."""

    def clean(self):
        super().clean()
        if not self.initial_forms:  # a project being added gets its creator as owner
            return
        # The check below must only count rows that save into this project's accesses.
        # Rows sharing an id all save into the same access, the last one winning, and a
        # row with the id of another project's access is not saved: either would let an
        # owner row hide the demotion of the only owner.
        access_ids = [form.instance.pk for form in self.initial_forms]
        project_access_ids = {access.pk for access in self.get_queryset()}
        if len(access_ids) != len(set(access_ids)) or not project_access_ids.issuperset(access_ids):
            raise ValidationError(
                "An access is listed twice or belongs to another project: "
                "reload the page and try again."
            )
        if not any(
            form.cleaned_data.get("role") == models.ProjectRoleChoices.OWNER
            for form in self.initial_forms
        ):
            raise ValidationError(
                "A project needs at least one owner: add the new owner, save, "
                "then change this role."
            )


class ChatProjectAccessInline(admin.TabularInline):
    """Users of a project and their role, listed on the project change page.

    The user of an existing access is shown as text: an autocomplete widget on every
    row would fetch its user in one query per row. Users are added in
    `ChatProjectAccessAddInline`.

    Accesses cannot be deleted here: removing a user also has to take their
    conversations out of the project, which a deleted row would not do.
    """

    model = models.ChatProjectAccess
    formset = ChatProjectAccessFormSet
    can_delete = False
    extra = 0
    fields = ("user", "role", "created_at")
    readonly_fields = ("user", "created_at")

    def get_queryset(self, request):
        """`user` is rendered on every row, so fetch it in the same query."""
        return super().get_queryset(request).select_related("user")

    def has_add_permission(self, request, obj=None):
        return False


class ChatProjectAccessAddFormSet(BaseInlineFormSet):
    """Refuse adding a user who already has an access to the project.

    The rows of this inline start empty, so Django's own uniqueness check only compares
    them with each other: a user already in the project would only fail when saved.
    """

    def clean(self):
        super().clean()
        added = [
            form
            for form in self.forms
            if form.cleaned_data.get("user") and not self._should_delete_form(form)
        ]
        existing = set(
            models.ChatProjectAccess.objects.filter(
                project_id=self.instance.pk, user__in=[form.cleaned_data["user"] for form in added]
            ).values_list("user_id", flat=True)
        )
        for form in added:
            if form.cleaned_data["user"].pk in existing:
                form.add_error("user", "This user already has an access to this project.")


class ChatProjectAccessAddInline(admin.TabularInline):
    """Empty rows to give users an access to the project."""

    model = models.ChatProjectAccess
    formset = ChatProjectAccessAddFormSet
    extra = 0
    autocomplete_fields = ("user",)
    fields = ("user", "role")
    verbose_name_plural = "add users"

    def get_queryset(self, request):
        """Existing accesses are listed by `ChatProjectAccessInline`."""
        return super().get_queryset(request).none()


@admin.register(models.ChatProject)
class ChatProjectAdmin(admin.ModelAdmin):
    """
    Admin class for the ChatProject model.

    Rights come from the accesses inline, not from `owner`, which only records who
    created the project: it is read-only once the project exists, and a project
    created here gives its creator the owner role.
    """

    inlines = (ChatProjectAccessInline, ChatProjectAccessAddInline)
    search_fields = ("id", "title", "accesses__user__email")
    ordering = ("-updated_at",)
    date_hierarchy = "created_at"
    list_filter = ("color", "icon")
    autocomplete_fields = ("owner",)
    list_select_related = ("owner",)
    list_display = (
        "id",
        "title",
        "owner",
        "users_count",
        "collection_id",
        "icon",
        "color",
        "created_at",
        "updated_at",
    )

    def get_queryset(self, request):
        """Count each project's users in the changelist query.

        A subquery, not `Count("accesses")`: an aggregate would join and group every
        query of the page, the pagination counts included, while Django leaves an
        unused subquery out of them.
        """
        users_count = (
            models.ChatProjectAccess.objects.filter(project=OuterRef("pk"))
            .values("project")
            .annotate(count=Count("pk"))
            .values("count")
        )
        return (
            super()
            .get_queryset(request)
            .annotate(users_count=Coalesce(Subquery(users_count), Value(0)))
        )

    def get_search_results(self, request, queryset, search_term):
        """Drop the duplicates a search on users' emails makes, without `DISTINCT`.

        Django would add `DISTINCT` over every column, `llm_instructions` included;
        filtering on the matching ids keeps one row per project instead.
        """
        matches, may_have_duplicates = super().get_search_results(request, queryset, search_term)
        if not may_have_duplicates:
            return matches, False
        return queryset.filter(pk__in=matches.values("pk")), False

    @admin.display(description="Users", ordering="users_count")
    def users_count(self, obj):
        """Number of users with an access to the project."""
        return obj.users_count

    def get_object(self, request, object_id, from_field=None):
        """Lock the project and its accesses before a POST reads them.

        The admin runs the whole POST in one transaction, so the lock covers the owner
        check of `ChatProjectAccessFormSet` and the saves after it: two people editing
        roles at the same time cannot leave the project without an owner.
        """
        obj = super().get_object(request, object_id, from_field)
        if obj is not None and request.method == "POST":
            models.ChatProject.objects.select_for_update().filter(pk=obj.pk).first()
            list(models.ChatProjectAccess.objects.select_for_update().filter(project=obj))
        return obj

    def get_readonly_fields(self, request, obj=None):
        """The creator is set when the project is created, never moved afterwards."""
        if obj is not None:
            return ("owner",)
        return ()

    def get_form(self, request, obj=None, change=False, **kwargs):
        """Require the creator of a project added here: they become its owner.

        The model allows none, for projects whose creator's account is deleted.
        """
        form = super().get_form(request, obj, change=change, **kwargs)
        if obj is None:
            form.base_fields["owner"].required = True
        return form

    def save_formset(self, request, form, formset, change):
        """Cancel the invitations that people whose role changed can no longer send.

        Same rule as `change_role` in the API. `get_object` locked the project.
        """
        super().save_formset(request, form, formset, change)
        if isinstance(formset, ChatProjectAccessFormSet):
            for access, _changed_fields in formset.changed_objects:
                cancel_invitations_beyond_role(access, access.role)

    def save_related(self, request, form, formsets, change):
        """Give the creator of a project added here the owner role.

        Runs after the inline is saved, so the creator ends up owner even when the
        inline also listed them with a lower role.
        """
        super().save_related(request, form, formsets, change)
        if not change:
            models.ChatProjectAccess.objects.update_or_create(
                project=form.instance,
                user=form.instance.owner,
                defaults={"role": models.ProjectRoleChoices.OWNER},
            )
