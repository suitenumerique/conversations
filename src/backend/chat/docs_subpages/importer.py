"""Bring the sub-pages of a Docs document into a conversation, page by page.

``run_import`` runs in a Celery task: it plans the pages (breadth-first crawl),
then fetches each one as the user, stores it as a regular Docs snapshot and
indexes it, moving its ``DocsImportItem`` through the states of ``states``.
Every Docs call waits on the user's request bucket; a throttled call honours
Docs' ``Retry-After``.
"""

import asyncio
import uuid

from django.core.exceptions import PermissionDenied
from django.db import transaction
from django.utils import timezone

import structlog
from asgiref.sync import sync_to_async

from core.log_fields import safe_error_fields
from core.models import DocsSubpagesSettings

from chat import models
from chat.agent_rag.snapshot_indexing import index_snapshot
from chat.docs_client import (
    DEFAULT_RETRY_AFTER_SECONDS,
    DocsClient,
    DocsDocument,
    DocsFetchError,
    DocsFetchFailure,
)
from chat.docs_snapshots import (
    delete_replaced_snapshots,
    discard_snapshots,
    snapshot_failure,
    store_snapshot,
)
from chat.docs_subpages.crawl import SelectionEntry, plan_import
from chat.docs_subpages.session import LiveSession, load_user_session
from chat.docs_subpages.states import FAILURE_STATE, StaleItem, atransition
from chat.docs_subpages.throttle import DocsRequestBucket

logger = structlog.get_logger(__name__)

ItemState = models.DocsImportItem.ItemState

# Retries of a call Docs throttled, each after its Retry-After.
MAX_RATE_LIMIT_RETRIES = 3

SKIP_MAX_IMPORT_SIZE = "max_import_size"
SKIP_MAX_PAGES_PER_CONVERSATION = "max_pages_per_conversation"
INDEXING_FAILED = "indexing_failed"
INTERRUPTED = "interrupted"

# The states a run moves pages through; proposed pages wait for the user.
_PROCESSING_STATES = (ItemState.SELECTED, ItemState.FETCHING, ItemState.INDEXING)

# The max_length of DocsImportItem.title.
_TITLE_MAX_LENGTH = 255

# Patched in tests: never really wait on a Retry-After.
_sleep = asyncio.sleep


async def _retry_rate_limited(call):
    """Await ``call()``, waiting out and retrying a throttled call up to 3 times."""
    for attempt in range(MAX_RATE_LIMIT_RETRIES + 1):
        try:
            return await call()
        except DocsFetchError as exc:
            if exc.reason != DocsFetchFailure.RATE_LIMITED or attempt == MAX_RATE_LIMIT_RETRIES:
                raise
            await _sleep(exc.retry_after or DEFAULT_RETRY_AFTER_SECONDS)
    raise AssertionError("unreachable: loop returns or raises")  # pragma: no cover


def _failure_of(exc: Exception) -> DocsFetchFailure:
    """The failure of a Docs call: no session token, or what Docs answered."""
    if isinstance(exc, PermissionDenied):
        return DocsFetchFailure.UNAUTHENTICATED
    return exc.reason


class _Import:  # pylint: disable=too-many-instance-attributes
    """One run of an import: its caps, its Docs access, and what it has spent."""

    def __init__(self, docs_import: models.DocsImport, session_key: str):
        self.docs_import = docs_import
        self.conversation = docs_import.conversation
        self.limits = docs_import.limits
        self.client = DocsClient()
        self.session = LiveSession(session_key)
        self.bucket = DocsRequestBucket(
            docs_import.created_by_id, self.limits["docs_requests_per_minute"]
        )
        self.semaphore = asyncio.Semaphore(self.limits["fetch_concurrency"])
        self.total_size = 0
        self.unauthenticated = False
        self.size_capped = False
        self.gone = False

    def _items(self, *states):
        return models.DocsImportItem.objects.filter(
            docs_import=self.docs_import, state__in=states
        ).order_by("position")

    async def exists(self) -> bool:
        """Whether the import is still there (its conversation may have been deleted)."""
        return await models.DocsImport.objects.filter(pk=self.docs_import.pk).aexists()

    async def _move(self, item, to: str, reason: str = "", **fields) -> None:
        """Transition ``item``; a page cancelled meanwhile is left as it is."""
        try:
            await atransition(item, to, reason, **fields)
        except StaleItem:
            if not await self.exists():
                self.gone = True
            raise

    # Planning

    async def add_selection_items(self) -> None:
        """Store the explicitly selected pages, so a failed crawl still shows them."""
        items = [
            models.DocsImportItem(
                docs_document_id=uuid.UUID(entry["docs_id"]),
                depth=1,
                position=position,
                state=ItemState.SELECTED,
            )
            for position, entry in enumerate(self.docs_import.selection)
        ]
        await sync_to_async(models.DocsImportItem.objects.add_items)(self.docs_import, items)

    async def plan(self) -> None:
        """Crawl the tree and store its pages: selected, or skipped with the cap they hit."""
        selection = [
            SelectionEntry(uuid.UUID(entry["docs_id"]), bool(entry.get("subtree")))
            for entry in self.docs_import.selection
        ]
        try:
            result = await _retry_rate_limited(
                lambda: plan_import(
                    self.client,
                    self.session,
                    self.bucket,
                    root_id=self.docs_import.root_docs_id,
                    mode=self.docs_import.mode,
                    selection=selection,
                    limits=self.limits,
                )
            )
        except (DocsFetchError, PermissionDenied) as exc:
            failure = _failure_of(exc)
            logger.warning(
                "docs_import_crawl_failed", import_id=self.docs_import.pk, reason=failure
            )
            if self.docs_import.mode == models.DocsImport.Mode.EXPLICIT:
                await self.add_selection_items()
            await self.fail_selected(failure)
            return

        items = [
            models.DocsImportItem(
                docs_document_id=planned.docs_id,
                parent_docs_id=planned.parent_docs_id,
                depth=planned.depth,
                position=planned.position,
                title=planned.title[:_TITLE_MAX_LENGTH],
                docs_updated_at=planned.docs_updated_at,
                state=ItemState.SKIPPED if planned.skip_reason else ItemState.SELECTED,
                failure_reason=planned.skip_reason or "",
            )
            for planned in result.items
        ]
        await sync_to_async(models.DocsImportItem.objects.add_items)(self.docs_import, items)
        logger.info(
            "docs_import_planned",
            import_id=self.docs_import.pk,
            items=len(items),
            more_skipped=result.more_skipped,
        )

    async def fail_selected(self, failure: DocsFetchFailure) -> None:
        """Fail every queued page with ``failure``."""
        async for item in self._items(ItemState.SELECTED):
            try:
                await self._move(item, FAILURE_STATE[failure], failure.value)
            except StaleItem:
                if self.gone:
                    return

    async def cap_conversation(self) -> None:
        """Skip the queued pages that would take the conversation over its Docs snapshots cap.

        A page the conversation already holds a snapshot of costs nothing: its
        snapshot is replaced.
        """
        snapshotted = {
            docs_id
            async for docs_id in models.ChatConversationAttachment.objects.filter(
                conversation=self.conversation, docs_document_id__isnull=False
            )
            .values_list("docs_document_id", flat=True)
            .distinct()
        }
        room = self.limits["max_pages_per_conversation"] - len(snapshotted)
        async for item in self._items(ItemState.SELECTED):
            if item.docs_document_id in snapshotted:
                continue
            if room > 0:
                room -= 1
                continue
            try:
                await self._move(item, ItemState.SKIPPED, SKIP_MAX_PAGES_PER_CONVERSATION)
            except StaleItem:
                if self.gone:
                    return

    # Fetching

    async def fetch_all(self) -> None:
        """Process the queued pages, ``fetch_concurrency`` at a time."""
        self.total_size = sum(
            [
                size or 0
                async for size in self._items(ItemState.READY).values_list(
                    "attachment__size", flat=True
                )
            ]
        )
        items = [item async for item in self._items(ItemState.SELECTED)]
        await asyncio.gather(*(self._process(item) for item in items))

    async def _process(self, item) -> None:
        async with self.semaphore:
            if self.gone:
                return
            if not await self.exists():
                self.gone = True
                return
            try:
                await self._process_item(item)
            except StaleItem:
                logger.info("docs_import_item_changed", item_id=item.pk, gone=self.gone)
            except Exception as exc:  # pylint: disable=broad-except #noqa: BLE001
                # A page never stays loading: that would block the conversation.
                logger.error("docs_import_item_failed", item_id=item.pk, **safe_error_fields(exc))
                await models.DocsImportItem.objects.filter(
                    pk=item.pk, state__in=_PROCESSING_STATES
                ).aupdate(
                    state=ItemState.FAILED_UNAVAILABLE,
                    failure_reason=DocsFetchFailure.UNAVAILABLE.value,
                    updated_at=timezone.now(),
                )

    async def _reusable_snapshot(self, item) -> uuid.UUID | None:
        """The snapshot of the same, unchanged page another import of the conversation holds."""
        if item.docs_updated_at is None:
            return None
        return await (
            models.DocsImportItem.objects.filter(
                docs_import__conversation=self.conversation,
                docs_document_id=item.docs_document_id,
                docs_updated_at=item.docs_updated_at,
                state=ItemState.READY,
                attachment__isnull=False,
            )
            .exclude(pk=item.pk)
            .values_list("attachment_id", flat=True)
            .afirst()
        )

    async def _fetch(self, docs_id: uuid.UUID) -> DocsDocument:
        async def call():
            await self.bucket.wait()
            return await self.client.fetch_document_markdown(docs_id, self.session)

        return await _retry_rate_limited(call)

    def _check_content(self, document: DocsDocument) -> bytes:
        if not document.content.strip():
            raise DocsFetchError(DocsFetchFailure.EMPTY)
        content = document.content.encode("utf-8")
        if len(content) > self.limits["max_page_size"]:
            raise DocsFetchError(DocsFetchFailure.TOO_LARGE)
        return content

    async def _process_item(self, item) -> None:
        """Take one page from ``selected`` to a terminal state."""
        if self.unauthenticated:
            failure = DocsFetchFailure.UNAUTHENTICATED
            await self._move(item, FAILURE_STATE[failure], failure.value)
            return
        if self.size_capped:
            await self._move(item, ItemState.SKIPPED, SKIP_MAX_IMPORT_SIZE)
            return
        if attachment_id := await self._reusable_snapshot(item):
            await self._move(item, ItemState.READY, attachment_id=attachment_id)
            return

        await self._move(item, ItemState.FETCHING)
        try:
            document = await self._fetch(item.docs_document_id)
            content = self._check_content(document)
        except (DocsFetchError, PermissionDenied) as exc:
            failure = _failure_of(exc)
            self.unauthenticated |= failure == DocsFetchFailure.UNAUTHENTICATED
            await self._move(item, FAILURE_STATE[failure], failure.value)
            return

        # Checked and counted in one step: the event loop runs one page at a time here.
        if self.total_size + len(content) > self.limits["max_import_size"]:
            self.size_capped = True
            await self._move(item, ItemState.SKIPPED, SKIP_MAX_IMPORT_SIZE)
            return
        self.total_size += len(content)

        try:
            snapshot = await store_snapshot(
                self.conversation,
                self.docs_import.created_by,
                item.docs_document_id,
                document,
                content,
            )
        except Exception as exc:  # pylint: disable=broad-except #noqa: BLE001
            self.total_size -= len(content)
            failure = snapshot_failure(exc, item.docs_document_id)
            await self._move(item, FAILURE_STATE[failure], failure.value)
            return

        await self._index(item, snapshot, document, len(content))

    async def _index(self, item, snapshot, document: DocsDocument, size: int) -> None:
        """Index a stored snapshot; it replaces the page's previous ones once ready."""
        try:
            await self._move(
                item,
                ItemState.INDEXING,
                title=(document.title or item.title)[:_TITLE_MAX_LENGTH],
            )
            try:
                await index_snapshot(snapshot)
            except Exception as exc:  # pylint: disable=broad-except #noqa: BLE001
                # No traceback: the error text can quote the document.
                logger.error(
                    "docs_import_indexing_failed", item_id=item.pk, **safe_error_fields(exc)
                )
                await discard_snapshots(self.conversation, [snapshot])
                self.total_size -= size
                await self._move(item, ItemState.FAILED_UNAVAILABLE, INDEXING_FAILED)
                return
            await self._move(item, ItemState.READY, attachment=snapshot)
        except StaleItem:
            # Cancelled or deleted meanwhile: the snapshot is nobody's.
            await discard_snapshots(self.conversation, [snapshot])
            raise
        await self._replace_previous(snapshot)

    async def _replace_previous(self, snapshot) -> None:
        """Point every import of the conversation at the new snapshot, then drop the old ones."""
        await (
            models.DocsImportItem.objects.filter(
                docs_import__conversation=self.conversation,
                attachment__docs_document_id=snapshot.docs_document_id,
            )
            .exclude(attachment=snapshot)
            .aupdate(attachment=snapshot)
        )
        await delete_replaced_snapshots(self.conversation, [snapshot])

    async def finish(self) -> None:
        """Mark the import done once none of its pages is still being processed."""
        if await self._items(*_PROCESSING_STATES).aexists():
            return
        await models.DocsImport.objects.filter(
            pk=self.docs_import.pk, status=models.DocsImport.Status.RUNNING
        ).aupdate(status=models.DocsImport.Status.DONE, updated_at=timezone.now())


async def _load(import_id: uuid.UUID) -> models.DocsImport | None:
    docs_import = await (
        models.DocsImport.objects.select_related("conversation", "created_by")
        .filter(pk=import_id)
        .afirst()
    )
    if docs_import is None:
        logger.info("docs_import_gone", import_id=import_id)
        return None
    if docs_import.status != models.DocsImport.Status.RUNNING:
        logger.info("docs_import_not_running", import_id=import_id, status=docs_import.status)
        return None
    if not docs_import.limits:
        docs_import.limits = await sync_to_async(
            lambda: DocsSubpagesSettings.get_solo().as_limits()
        )()
        await docs_import.asave(update_fields=["limits", "updated_at"])
    return docs_import


async def run_import(import_id: uuid.UUID, session_key: str, *, crawl: bool = True) -> None:
    """Plan, fetch, store and index the pages of a running import.

    ``crawl=False`` (Retry) processes only the pages queued again, without
    listing the tree. A session without a token fails every queued page
    without calling Docs. A deleted import or conversation stops the run.
    """
    docs_import = await _load(import_id)
    if docs_import is None:
        return
    run = _Import(docs_import, session_key)

    if await sync_to_async(load_user_session)(session_key) is None:
        if crawl and docs_import.mode == models.DocsImport.Mode.EXPLICIT:
            await run.add_selection_items()
        await run.fail_selected(DocsFetchFailure.UNAUTHENTICATED)
    else:
        if crawl:
            await run.plan()
        await run.cap_conversation()
        await run.fetch_all()

    if run.gone or not await run.exists():
        logger.info("docs_import_gone", import_id=import_id)
        return
    await run.finish()


def fail_interrupted_items(import_id: uuid.UUID) -> None:
    """Fail the pages a killed run left loading, so they can be retried, and end the import."""
    failed = models.DocsImportItem.objects.filter(
        docs_import_id=import_id, state__in=_PROCESSING_STATES
    ).update(
        state=ItemState.FAILED_UNAVAILABLE, failure_reason=INTERRUPTED, updated_at=timezone.now()
    )
    models.DocsImport.objects.filter(pk=import_id, status=models.DocsImport.Status.RUNNING).update(
        status=models.DocsImport.Status.DONE, updated_at=timezone.now()
    )
    logger.warning("docs_import_interrupted", import_id=import_id, failed=failed)


def enqueue_import(docs_import: models.DocsImport, session_key: str, *, crawl: bool = True) -> None:
    """Run the import in a worker once the current transaction commits.

    Only the import id and the session key reach the broker, never the token.
    """
    from chat.tasks import import_docs_subpages_task  # noqa: PLC0415  # pylint: disable=import-outside-toplevel

    transaction.on_commit(
        lambda: import_docs_subpages_task.delay(str(docs_import.pk), session_key, crawl=crawl)
    )
