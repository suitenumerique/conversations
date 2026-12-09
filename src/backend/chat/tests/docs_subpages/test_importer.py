"""Tests for the import of Docs sub-pages into a conversation."""
# pylint: disable=too-many-lines

import asyncio
import re
import uuid
from datetime import UTC, datetime
from importlib import import_module
from unittest.mock import AsyncMock, patch

from django.conf import settings as django_settings

import httpx
import pytest
import respx
from asgiref.sync import sync_to_async

from core.models import DocsSubpagesSettings

from chat import models
from chat.docs_subpages import importer
from chat.factories import (
    ChatConversationAttachmentFactory,
    ChatConversationFactory,
    DocsImportFactory,
    DocsImportItemFactory,
)

pytestmark = pytest.mark.django_db(transaction=True)

ItemState = models.DocsImportItem.ItemState
ROOT = uuid.UUID("00000000-0000-0000-0000-0000000000aa")
API = "http://docs.example.com/external_api/v1.0/"
UPDATED_AT = "2026-11-02T10:00:00Z"


_NAMES: dict[uuid.UUID, str] = {}


def _id(name: str) -> uuid.UUID:
    docs_id = uuid.uuid5(ROOT, name)
    _NAMES[docs_id] = name
    return docs_id


def _child(name, numchild=0, depth=2):
    return {
        "id": str(_id(name)),
        "title": name,
        "numchild": numchild,
        "depth": depth,
        "excerpt": "",
        "updated_at": UPDATED_AT,
    }


def _page(name, content=None):
    return httpx.Response(200, json={"title": name, "content": content or f"# {name}\n\nBody"})


class DocsServer:
    """Docs in memory behind respx: a tree of children and the content of each page.

    ``pages`` maps a page name to a response, or to a list of responses served in
    turn (the last one repeats). Unknown pages answer their title as content.
    """

    def __init__(self, tree=None, pages=None):
        self.tree = {
            ROOT if name == "root" else _id(name): children
            for name, children in (tree or {}).items()
        }
        self.pages = {_id(name): response for name, response in (pages or {}).items()}
        self.calls = []

    def install(self, router):
        """Route the Docs API to this server."""
        api = re.escape(API)
        router.get(url__regex=rf"^{api}documents/(?P<docs_id>[0-9a-f-]+)/children/").mock(
            side_effect=self._children
        )
        router.get(url__regex=rf"^{api}documents/(?P<docs_id>[0-9a-f-]+)/formatted-content/").mock(
            side_effect=self._content
        )

    def _children(self, request, docs_id):
        self.calls.append(("children", uuid.UUID(docs_id), request.headers["Authorization"]))
        children = self.tree.get(uuid.UUID(docs_id), [])
        return httpx.Response(200, json={"count": len(children), "next": None, "results": children})

    def _content(self, request, docs_id):
        docs_id = uuid.UUID(docs_id)
        self.calls.append(("content", docs_id, request.headers["Authorization"]))
        response = self.pages.get(docs_id)
        if response is None:
            return _page(_NAMES.get(docs_id, str(docs_id)))
        if isinstance(response, list):
            return response.pop(0) if len(response) > 1 else response[0]
        return response

    def fetched(self):
        """Ids of the pages whose content was read, in call order."""
        return [docs_id for kind, docs_id, _ in self.calls if kind == "content"]


class FakeBucket:
    """Grants every Docs request at once and counts them."""

    instances = []

    def __init__(self, user_id, per_minute):
        self.user_id = user_id
        self.per_minute = per_minute
        self.waits = 0
        FakeBucket.instances.append(self)

    async def wait(self):
        """Grant at once."""
        self.waits += 1


@pytest.fixture(autouse=True, name="docs_settings")
def docs_settings_fixture(settings):
    """Point the Docs client at the fake server."""
    settings.DOCS_BASE_URL = "http://docs.example.com/"
    settings.DOCS_API_TIMEOUT = 5
    FakeBucket.instances = []


@pytest.fixture(name="indexed")
def indexed_fixture():
    """Replace RAG indexing: record the snapshots, mark them indexed."""
    calls = []

    async def fake_index(attachment):
        calls.append(attachment)
        await models.ChatConversationAttachment.objects.filter(pk=attachment.pk).aupdate(
            rag_document_id=f"rag-{attachment.pk}", is_indexed=True
        )

    with patch.object(importer, "index_snapshot", side_effect=fake_index) as mock:
        mock.calls = calls
        yield mock


@pytest.fixture(autouse=True, name="sleeps")
def sleeps_fixture():
    """Never really wait on a Retry-After; record the waits."""
    with patch.object(importer, "_sleep", new=AsyncMock()) as sleep:
        yield sleep


@pytest.fixture(autouse=True)
def fake_bucket():
    """Count the throttle tokens instead of spending real ones."""
    with patch.object(importer, "DocsRequestBucket", FakeBucket):
        yield


def _session_key(**data):
    store = import_module(django_settings.SESSION_ENGINE).SessionStore()
    store.update({"oidc_access_token": "tok"} | data)
    store.save()
    return store.session_key


def _limits(**overrides):
    return DocsSubpagesSettings.get_solo().as_limits() | overrides


@sync_to_async
def _import(conversation=None, *, mode="all", selection=(), **limits):
    kwargs = {"conversation": conversation} if conversation else {}
    return DocsImportFactory(
        root_docs_id=ROOT,
        mode=mode,
        selection=[{"docs_id": str(_id(name)), "subtree": subtree} for name, subtree in selection],
        limits=_limits(**limits),
        status=models.DocsImport.Status.RUNNING,
        **kwargs,
    )


@sync_to_async
def _items(docs_import):
    return {
        item.title or str(item.docs_document_id): (item.state, item.failure_reason)
        for item in models.DocsImportItem.objects.filter(docs_import=docs_import)
    }


@sync_to_async
def _snapshots(conversation_id):
    return list(
        models.ChatConversationAttachment.objects.filter(
            conversation_id=conversation_id, docs_document_id__isnull=False
        ).order_by("created_at")
    )


async def _run(server, docs_import, session_key=None, **kwargs):
    with respx.mock(assert_all_called=False) as router:
        server.install(router)
        await importer.run_import(docs_import.pk, session_key or _session_key(), **kwargs)
    await docs_import.arefresh_from_db()


TREE = {
    "root": [_child("A", numchild=1), _child("B")],
    "A": [_child("A1", depth=3)],
}


@pytest.mark.asyncio
async def test_run_import_happy_path(indexed):
    """Every page is fetched as the user, stored, indexed and ready."""
    docs_import = await _import()
    server = DocsServer(TREE)

    await _run(server, docs_import, _session_key(oidc_access_token="user-token"))

    assert await _items(docs_import) == {
        "A": (ItemState.READY, ""),
        "B": (ItemState.READY, ""),
        "A1": (ItemState.READY, ""),
    }
    assert docs_import.status == models.DocsImport.Status.DONE
    snapshots = await _snapshots(docs_import.conversation_id)
    assert {snapshot.docs_document_id for snapshot in snapshots} == {
        _id("A"),
        _id("B"),
        _id("A1"),
    }
    assert {snapshot.file_name for snapshot in snapshots} == {"A.md", "B.md", "A1.md"}
    assert len(indexed.calls) == 3
    assert {auth for _, _, auth in server.calls} == {"Bearer user-token"}
    # 2 listings (root, A) + 3 pages, each behind the throttle.
    assert FakeBucket.instances[0].waits == 5
    assert FakeBucket.instances[0].user_id == docs_import.created_by_id
    assert FakeBucket.instances[0].per_minute == 40


@pytest.mark.asyncio
async def test_run_import_links_items_to_their_snapshot(indexed):
    """A ready item points at its snapshot and takes the Docs title."""
    docs_import = await _import(mode="explicit", selection=[("A", False)])

    await _run(DocsServer(pages={"A": _page("Real title")}), docs_import)

    item = await models.DocsImportItem.objects.select_related("attachment").aget(
        docs_import=docs_import
    )
    assert item.state == ItemState.READY
    assert item.title == "Real title"
    assert item.attachment.docs_document_id == _id("A")
    assert item.attachment.rag_document_id == f"rag-{item.attachment.pk}"
    assert len(indexed.calls) == 1


@pytest.mark.asyncio
async def test_run_import_truncates_long_titles(indexed):
    """A Docs title longer than the column is cut, not an error."""
    docs_import = await _import(mode="explicit", selection=[("A", False)])

    await _run(DocsServer(pages={"A": _page("x" * 400)}), docs_import)

    item = await models.DocsImportItem.objects.aget(docs_import=docs_import)
    assert item.state == ItemState.READY
    assert item.title == "x" * 255
    assert len(indexed.calls) == 1


@pytest.mark.asyncio
async def test_run_import_mixed_failures(indexed):
    """Each Docs answer lands in its own state; one failure never stops the rest."""
    names = ["forbidden", "gone", "empty", "huge", "down", "fine"]
    docs_import = await _import(mode="explicit", selection=[(name, False) for name in names])
    server = DocsServer(
        pages={
            "forbidden": httpx.Response(403),
            "gone": httpx.Response(404),
            "empty": _page("empty", "  \n "),
            "huge": _page("huge", "x" * 2_000_000),
            "down": httpx.Response(502),
        }
    )

    await _run(server, docs_import)

    states = {
        item.docs_document_id: item.state
        async for item in models.DocsImportItem.objects.filter(docs_import=docs_import)
    }
    assert states == {
        _id("forbidden"): ItemState.FORBIDDEN,
        _id("gone"): ItemState.NOT_FOUND,
        _id("empty"): ItemState.EMPTY,
        _id("huge"): ItemState.TOO_LARGE,
        _id("down"): ItemState.FAILED_UNAVAILABLE,
        _id("fine"): ItemState.READY,
    }
    assert docs_import.status == models.DocsImport.Status.DONE
    assert [s.docs_document_id for s in await _snapshots(docs_import.conversation_id)] == [
        _id("fine")
    ]
    assert len(indexed.calls) == 1


@pytest.mark.asyncio
async def test_429_retried_then_ready(indexed, sleeps):
    """A throttled page waits for Retry-After, then is read."""
    docs_import = await _import(mode="explicit", selection=[("A", False)])
    server = DocsServer(
        pages={"A": [httpx.Response(429, headers={"Retry-After": "7"}), _page("A")]}
    )

    await _run(server, docs_import)

    assert await _items(docs_import) == {"A": (ItemState.READY, "")}
    assert server.fetched() == [_id("A"), _id("A")]
    sleeps.assert_awaited_once_with(7)
    assert len(indexed.calls) == 1


@pytest.mark.asyncio
async def test_429_three_times_is_failed_unavailable(indexed, sleeps):
    """After 3 retries a throttled page fails, retryable."""
    docs_import = await _import(mode="explicit", selection=[("A", False)])
    server = DocsServer(pages={"A": [httpx.Response(429, headers={"Retry-After": "2"})]})

    await _run(server, docs_import)

    assert await _items(docs_import) == {
        str(_id("A")): (ItemState.FAILED_UNAVAILABLE, "rate_limited")
    }
    assert len(server.fetched()) == 4
    assert sleeps.await_count == 3
    assert not indexed.calls


@pytest.mark.asyncio
async def test_session_expired_mid_import(indexed):
    """Review Focus 1: once the token is gone, the rest fail without calling Docs."""
    session_key = _session_key()
    docs_import = await _import(
        mode="explicit", selection=[("A", False), ("B", False), ("C", False)], fetch_concurrency=1
    )

    async def expire_after_first(attachment):
        indexed.calls.append(attachment)
        store = import_module(django_settings.SESSION_ENGINE).SessionStore(session_key)
        await sync_to_async(store.load)()
        store.pop("oidc_access_token")
        await sync_to_async(store.save)()

    indexed.side_effect = expire_after_first
    server = DocsServer()

    await _run(server, docs_import, session_key)

    assert await _items(docs_import) == {
        "A": (ItemState.READY, ""),
        str(_id("B")): (ItemState.FAILED_UNAUTHENTICATED, "unauthenticated"),
        str(_id("C")): (ItemState.FAILED_UNAUTHENTICATED, "unauthenticated"),
    }
    assert server.fetched() == [_id("A")]
    assert docs_import.status == models.DocsImport.Status.DONE


@pytest.mark.asyncio
async def test_missing_session_fails_every_item_without_calling_docs(indexed):
    """An expired session at start never reaches Docs."""
    docs_import = await _import(mode="explicit", selection=[("A", True), ("B", False)])
    server = DocsServer(TREE)

    await _run(server, docs_import, "expired-session-key")

    assert set((await _items(docs_import)).values()) == {
        (ItemState.FAILED_UNAUTHENTICATED, "unauthenticated")
    }
    assert not server.calls
    assert not indexed.calls
    assert docs_import.status == models.DocsImport.Status.DONE


@pytest.mark.asyncio
async def test_crawl_failure_fails_selected_items(indexed):
    """A listing Docs refuses fails the queued pages with its reason."""
    docs_import = await _import(mode="explicit", selection=[("A", True)])
    server = DocsServer()

    with respx.mock(assert_all_called=False) as router:
        router.get(url__regex=r".*/children/").mock(return_value=httpx.Response(403))
        server.install(router)
        await importer.run_import(docs_import.pk, _session_key())

    assert await _items(docs_import) == {str(_id("A")): (ItemState.FORBIDDEN, "forbidden")}
    assert not indexed.calls


def test_token_never_in_task_args():
    """Only the import id and the session key cross the broker."""
    docs_import = DocsImportFactory()

    with patch("chat.tasks.import_docs_subpages_task.delay") as delay:
        importer.enqueue_import(docs_import, "session-key")

    delay.assert_called_once_with(str(docs_import.pk), "session-key", crawl=True)


@pytest.mark.asyncio
async def test_conversation_deleted_mid_import(indexed):
    """Review Focus 4: the task stops cleanly on the missing rows."""
    conversation = await sync_to_async(ChatConversationFactory)()
    conversation_id = conversation.pk
    docs_import = await _import(
        conversation,
        mode="explicit",
        selection=[("A", False), ("B", False), ("C", False)],
        fetch_concurrency=1,
    )

    async def delete_conversation(attachment):
        indexed.calls.append(attachment)
        await models.ChatConversation.objects.filter(pk=conversation_id).adelete()

    indexed.side_effect = delete_conversation
    server = DocsServer()

    with respx.mock(assert_all_called=False) as router:
        server.install(router)
        await importer.run_import(docs_import.pk, _session_key())

    assert server.fetched() == [_id("A")]
    assert not await models.ChatConversationAttachment.objects.filter(
        conversation_id=conversation_id
    ).aexists()
    assert not await models.DocsImport.objects.filter(pk=docs_import.pk).aexists()


@pytest.mark.asyncio
async def test_import_gone_before_start():
    """An import deleted before the task runs is a no-op."""
    with respx.mock() as router:
        await importer.run_import(uuid.uuid4(), _session_key())
    assert not router.calls


@pytest.mark.asyncio
@pytest.mark.usefixtures("indexed")
async def test_only_running_imports_are_processed():
    """A proposal the user has not confirmed is never fetched."""
    docs_import = await _import()
    docs_import.status = models.DocsImport.Status.PROPOSED
    await docs_import.asave(update_fields=["status"])
    server = DocsServer(TREE)

    await _run(server, docs_import)

    assert not server.calls
    assert docs_import.status == models.DocsImport.Status.PROPOSED


@pytest.mark.asyncio
@pytest.mark.usefixtures("indexed")
async def test_dedup_with_pasted_snapshot():
    """Review Focus 2: a pasted page imported again keeps one snapshot."""
    conversation = await sync_to_async(ChatConversationFactory)()
    pasted = await sync_to_async(ChatConversationAttachmentFactory)(
        conversation=conversation, docs_document_id=_id("A")
    )
    docs_import = await _import(conversation, mode="explicit", selection=[("A", False)])

    await _run(DocsServer(), docs_import)

    snapshots = await _snapshots(conversation.pk)
    assert len(snapshots) == 1
    assert snapshots[0].pk != pasted.pk
    item = await models.DocsImportItem.objects.aget(docs_import=docs_import)
    assert item.attachment_id == snapshots[0].pk


@pytest.mark.asyncio
async def test_same_page_in_two_imports_reuses_the_snapshot(indexed):
    """Review Focus 2: an unchanged page ready in another import is not fetched again."""
    conversation = await sync_to_async(ChatConversationFactory)()
    first = await _import(conversation)
    await _run(DocsServer(TREE), first)
    assert len(indexed.calls) == 3

    second = await _import(conversation)
    server = DocsServer(TREE)
    await _run(server, second)

    assert set((await _items(second)).values()) == {(ItemState.READY, "")}
    assert server.fetched() == []
    assert len(indexed.calls) == 3
    assert len(await _snapshots(conversation.pk)) == 3
    reused = await models.DocsImportItem.objects.aget(docs_import=second, docs_document_id=_id("A"))
    original = await models.DocsImportItem.objects.aget(
        docs_import=first, docs_document_id=_id("A")
    )
    assert reused.attachment_id == original.attachment_id


@pytest.mark.asyncio
@pytest.mark.usefixtures("indexed")
async def test_replaced_snapshot_moves_other_items_to_the_new_one():
    """A page fetched again replaces its snapshot for every import that holds it."""
    conversation = await sync_to_async(ChatConversationFactory)()
    old = await sync_to_async(ChatConversationAttachmentFactory)(
        conversation=conversation, docs_document_id=_id("A")
    )
    other = await sync_to_async(DocsImportItemFactory)(
        docs_import__conversation=conversation,
        docs_document_id=_id("A"),
        state=ItemState.READY,
        attachment=old,
        docs_updated_at=datetime(2020, 1, 1, tzinfo=UTC),
    )
    docs_import = await _import(conversation)

    await _run(DocsServer(TREE), docs_import)

    item = await models.DocsImportItem.objects.aget(
        docs_import=docs_import, docs_document_id=_id("A")
    )
    await other.arefresh_from_db()
    assert other.attachment_id == item.attachment_id != old.pk
    assert not await models.ChatConversationAttachment.objects.filter(pk=old.pk).aexists()


@pytest.mark.asyncio
@pytest.mark.usefixtures("indexed")
async def test_import_size_cap_skips_rest():
    """Pages past the import's total size are skipped, not fetched."""
    content = "x" * 400
    docs_import = await _import(
        mode="explicit",
        selection=[("A", False), ("B", False), ("C", False)],
        max_import_size=1000,
        fetch_concurrency=1,
    )
    server = DocsServer(pages={name: _page(name, content) for name in "ABC"})

    await _run(server, docs_import)

    assert await _items(docs_import) == {
        "A": (ItemState.READY, ""),
        "B": (ItemState.READY, ""),
        str(_id("C")): (ItemState.SKIPPED, "max_import_size"),
    }
    assert docs_import.status == models.DocsImport.Status.DONE


@pytest.mark.asyncio
@pytest.mark.usefixtures("indexed")
async def test_conversation_cap_skips_rest():
    """The conversation's Docs snapshots count against its cap; the pasted root too."""
    conversation = await sync_to_async(ChatConversationFactory)()
    await sync_to_async(ChatConversationAttachmentFactory)(
        conversation=conversation, docs_document_id=ROOT
    )
    docs_import = await _import(conversation, max_pages_per_conversation=3)

    await _run(DocsServer(TREE), docs_import)

    assert await _items(docs_import) == {
        "A": (ItemState.READY, ""),
        "B": (ItemState.READY, ""),
        "A1": (ItemState.SKIPPED, "max_pages_per_conversation"),
    }


@pytest.mark.asyncio
@pytest.mark.usefixtures("indexed")
async def test_crawl_caps_become_skipped_items():
    """Pages cut by the crawl are stored skipped, with the cap as reason."""
    docs_import = await _import(max_pages_per_import=2)
    tree = {"root": [_child("A", numchild=1), _child("B"), _child("C")], "A": [_child("A1")]}

    await _run(DocsServer(tree), docs_import)

    # A1 is never listed: the cap is reached before A's level is walked.
    assert await _items(docs_import) == {
        "A": (ItemState.READY, ""),
        "B": (ItemState.READY, ""),
        "C": (ItemState.SKIPPED, "max_pages_per_import"),
    }


@pytest.mark.asyncio
@pytest.mark.usefixtures("indexed")
async def test_limits_frozen_at_start():
    """The import keeps the limits it started with, whatever the admin changes."""
    docs_import = await _import(mode="explicit", selection=[("A", False)], max_page_size=10)
    await sync_to_async(DocsSubpagesSettings.objects.update)(max_page_size=10_000_000)

    await _run(DocsServer(pages={"A": _page("A", "x" * 50)}), docs_import)

    assert await _items(docs_import) == {str(_id("A")): (ItemState.TOO_LARGE, "too_large")}


@pytest.mark.asyncio
@pytest.mark.usefixtures("indexed")
async def test_empty_limits_are_frozen_from_settings():
    """An import created without limits takes and keeps the current settings."""
    docs_import = await _import(mode="explicit", selection=[("A", False)])
    docs_import.limits = {}
    await docs_import.asave(update_fields=["limits"])

    await _run(DocsServer(), docs_import)

    assert (
        docs_import.limits
        == await sync_to_async(lambda: DocsSubpagesSettings.get_solo().as_limits())()
    )


@pytest.mark.asyncio
async def test_concurrency_never_exceeds_setting(indexed):
    """At most ``fetch_concurrency`` pages are processed at once."""
    in_flight = 0
    peak = 0

    async def slow_index(attachment):
        nonlocal in_flight, peak
        indexed.calls.append(attachment)
        in_flight += 1
        peak = max(peak, in_flight)
        await asyncio.sleep(0.05)
        in_flight -= 1

    indexed.side_effect = slow_index
    names = [f"P{index}" for index in range(7)]
    docs_import = await _import(
        mode="explicit", selection=[(name, False) for name in names], fetch_concurrency=2
    )

    await _run(DocsServer(), docs_import)

    assert len(indexed.calls) == 7
    assert peak == 2


@pytest.mark.asyncio
async def test_indexing_failure_is_failed_unavailable_and_discards_snapshot(indexed):
    """A snapshot that cannot be indexed is deleted; the page can be retried."""
    indexed.side_effect = RuntimeError("albert down")
    conversation = await sync_to_async(ChatConversationFactory)()
    previous = await sync_to_async(ChatConversationAttachmentFactory)(
        conversation=conversation, docs_document_id=_id("A")
    )
    docs_import = await _import(conversation, mode="explicit", selection=[("A", False)])

    await _run(DocsServer(), docs_import)

    assert await _items(docs_import) == {
        "A": (ItemState.FAILED_UNAVAILABLE, "indexing_failed"),
    }
    assert [s.pk for s in await _snapshots(conversation.pk)] == [previous.pk]


@pytest.mark.asyncio
@pytest.mark.usefixtures("indexed")
async def test_retry_processes_only_selected_items_without_crawling():
    """Retry re-queues failed pages: no new listing, ready ones untouched."""
    docs_import = await _import()
    ready = await sync_to_async(DocsImportItemFactory)(
        docs_import=docs_import, docs_document_id=_id("A"), title="A", state=ItemState.READY
    )
    await sync_to_async(DocsImportItemFactory)(
        docs_import=docs_import, docs_document_id=_id("B"), title="B", state=ItemState.SELECTED
    )
    server = DocsServer(TREE)

    await _run(server, docs_import, crawl=False)

    assert [kind for kind, _, _ in server.calls] == ["content"]
    assert await _items(docs_import) == {
        "A": (ItemState.READY, ""),
        "B": (ItemState.READY, ""),
    }
    await ready.arefresh_from_db()
    assert ready.attachment_id is None


@pytest.mark.asyncio
async def test_unexpected_error_fails_the_page_not_the_import(indexed):
    """A bug on one page never leaves it loading, nor stops the others."""
    docs_import = await _import(
        mode="explicit", selection=[("A", False), ("B", False)], fetch_concurrency=1
    )
    original = importer.store_snapshot
    calls = 0

    async def store_once_broken(*args):
        nonlocal calls
        calls += 1
        if calls == 1:
            raise AssertionError("unexpected")
        return await original(*args)

    with patch.object(importer, "store_snapshot", side_effect=store_once_broken):
        await _run(DocsServer(), docs_import)

    assert await _items(docs_import) == {
        str(_id("A")): (ItemState.FAILED_UNAVAILABLE, "unavailable"),
        "B": (ItemState.READY, ""),
    }
    assert docs_import.status == models.DocsImport.Status.DONE
    assert len(indexed.calls) == 1


@pytest.mark.asyncio
async def test_error_after_indexing_fails_the_page(indexed):
    """A page whose snapshot vanished while indexing fails instead of staying loading."""
    docs_import = await _import(mode="explicit", selection=[("A", False)])

    async def delete_snapshot(attachment):
        indexed.calls.append(attachment)
        await models.ChatConversationAttachment.objects.filter(pk=attachment.pk).adelete()

    indexed.side_effect = delete_snapshot

    await _run(DocsServer(), docs_import)

    assert await _items(docs_import) == {"A": (ItemState.FAILED_UNAVAILABLE, "unavailable")}
    assert docs_import.status == models.DocsImport.Status.DONE


def test_fail_interrupted_items():
    """Pages a killed run left loading become retryable failures; the import is done."""
    docs_import = DocsImportFactory(status=models.DocsImport.Status.RUNNING)
    loading = {
        state: DocsImportItemFactory(docs_import=docs_import, state=state)
        for state in (ItemState.SELECTED, ItemState.FETCHING, ItemState.INDEXING)
    }
    ready = DocsImportItemFactory(docs_import=docs_import, state=ItemState.READY)
    proposed = DocsImportItemFactory(docs_import=docs_import, state=ItemState.PROPOSED)

    importer.fail_interrupted_items(docs_import.pk)

    for item in loading.values():
        item.refresh_from_db()
        assert (item.state, item.failure_reason) == (ItemState.FAILED_UNAVAILABLE, "interrupted")
    ready.refresh_from_db()
    proposed.refresh_from_db()
    assert ready.state == ItemState.READY
    assert proposed.state == ItemState.PROPOSED
    docs_import.refresh_from_db()
    assert docs_import.status == models.DocsImport.Status.DONE
