"""Tests for the breadth-first planning of a Docs sub-pages import."""

import uuid

import pytest

from chat.docs_client import DocsChild, DocsChildrenPage
from chat.docs_subpages import crawl
from chat.docs_subpages.crawl import PlannedItem, SelectionEntry, plan_import

ROOT = uuid.UUID("00000000-0000-0000-0000-000000000000")
SESSION = {"oidc_access_token": "tok"}


def _limits(**overrides):
    return {"max_depth": 5, "max_pages_per_import": 50} | overrides


def _doc(title, numchild=0, depth=2):
    return DocsChild(
        id=uuid.uuid5(ROOT, title),
        title=title,
        numchild=numchild,
        depth=depth,
        excerpt="",
        updated_at=None,
    )


class FakeDocs:
    """A Docs tree in memory, paginated like the ``children`` endpoint."""

    def __init__(self, tree: dict[uuid.UUID, list[DocsChild]], count_extra: int = 0):
        self.tree = tree
        self.count_extra = count_extra
        self.calls = []

    async def list_children(self, document_id, session, *, page=1, page_size=50):
        """Return one page of ``document_id``'s children."""
        assert session is SESSION
        self.calls.append((document_id, page, page_size))
        children = self.tree[document_id]
        start = (page - 1) * page_size
        has_next = start + page_size < len(children) + self.count_extra
        return DocsChildrenPage(
            count=len(children) + self.count_extra,
            next_page=page + 1 if has_next else None,
            results=children[start : start + page_size],
        )


class FakeBucket:
    """Counts the tokens taken before each Docs call."""

    def __init__(self):
        self.waits = 0

    async def wait(self):
        """Grant at once."""
        self.waits += 1


async def _plan(docs, *, mode="all", selection=(), limits=None, known=None):
    bucket = FakeBucket()
    result = await plan_import(
        docs,
        SESSION,
        bucket,
        root_id=ROOT,
        mode=mode,
        selection=list(selection),
        limits=limits or _limits(),
        known=known or {},
    )
    assert bucket.waits == len(docs.calls)
    return result


@pytest.mark.asyncio
async def test_crawl_all_bfs_path_order(monkeypatch):
    """BFS in path order, every listing page read, leaves never listed."""
    monkeypatch.setattr(crawl, "CRAWL_PAGE_SIZE", 1)
    a, b, a1, a2 = _doc("A", numchild=2), _doc("B"), _doc("A1", depth=3), _doc("A2", depth=3)
    docs = FakeDocs({ROOT: [a, b], a.id: [a1, a2]})

    result = await _plan(docs)

    assert result.more_skipped == 0
    assert [(i.title, i.depth, i.parent_docs_id, i.position) for i in result.items] == [
        ("A", 1, ROOT, 0),
        ("B", 1, ROOT, 1),
        ("A1", 2, a.id, 2),
        ("A2", 2, a.id, 3),
    ]
    assert {i.skip_reason for i in result.items} == {None}
    # Two pages per non-leaf node; B (numchild 0) and the A* leaves cost no call.
    assert docs.calls == [(ROOT, 1, 1), (ROOT, 2, 1), (a.id, 1, 1), (a.id, 2, 1)]


@pytest.mark.asyncio
async def test_crawl_cuts_at_cap_and_stops_listing():
    """Over the cap: the first pages are planned, the rest skipped, no further listing."""
    children = [_doc(f"P{n:03}", numchild=200) for n in range(200)]
    # The root holds 250 children: the second listing page is never read.
    docs = FakeDocs({ROOT: children}, count_extra=50)

    result = await _plan(docs)

    assert docs.calls == [(ROOT, 1, 200)]
    planned = [i for i in result.items if i.skip_reason is None]
    skipped = [i for i in result.items if i.skip_reason == "max_pages_per_import"]
    assert [i.title for i in planned] == [f"P{n:03}" for n in range(50)]
    assert len(skipped) == 150
    assert [i.position for i in result.items] == list(range(200))
    # 50 root children never listed, plus the 200 sub-pages of every listed child.
    assert result.more_skipped == 50 + 200 * 200


@pytest.mark.asyncio
async def test_crawl_does_not_list_below_max_depth():
    """A page at ``max_depth`` is planned but its children are only counted."""
    a, a1 = _doc("A", numchild=1), _doc("A1", numchild=4, depth=3)
    docs = FakeDocs({ROOT: [a], a.id: [a1]})

    result = await _plan(docs, limits=_limits(max_depth=2))

    assert [(i.title, i.depth, i.skip_reason) for i in result.items] == [
        ("A", 1, None),
        ("A1", 2, None),
    ]
    assert docs.calls == [(ROOT, 1, 200), (a.id, 1, 200)]
    assert result.more_skipped == 4


@pytest.mark.asyncio
async def test_crawl_explicit_selection():
    """Plain entries taken as-is, subtrees crawled, too deep skipped, duplicates dropped."""
    parent, child = _doc("P", numchild=1, depth=2), _doc("A", depth=3)
    deep = _doc("D", depth=4)
    unknown = uuid.uuid4()
    docs = FakeDocs({parent.id: [child]})

    result = await _plan(
        docs,
        mode="explicit",
        selection=[
            SelectionEntry(docs_id=child.id, subtree=False),
            SelectionEntry(docs_id=parent.id, subtree=True),
            SelectionEntry(docs_id=deep.id, subtree=False),
            SelectionEntry(docs_id=unknown, subtree=False),
            SelectionEntry(docs_id=ROOT, subtree=True),
        ],
        limits=_limits(max_depth=2),
        known={doc.id: doc for doc in (parent, child, deep)},
    )

    assert result.items == [
        PlannedItem(child.id, None, 2, "A", None, 0, None),
        PlannedItem(parent.id, None, 1, "P", None, 1, None),
        PlannedItem(deep.id, None, 3, "D", None, 2, "max_depth"),
        PlannedItem(unknown, None, 1, "", None, 3, None),
    ]
    assert docs.calls == [(parent.id, 1, 200)]


@pytest.mark.asyncio
async def test_crawl_explicit_overlapping_and_cut_subtrees():
    """A page picked alone still has its subtree walked when its parent's subtree is picked;
    a picked subtree cut by a cap counts its children as left out."""
    parent, child = _doc("P", numchild=1, depth=2), _doc("A", numchild=1, depth=3)
    grandchild = _doc("G", depth=4)
    too_deep = _doc("Q", numchild=3, depth=5)
    docs = FakeDocs({parent.id: [child], child.id: [grandchild]})

    result = await _plan(
        docs,
        mode="explicit",
        selection=[
            SelectionEntry(docs_id=child.id, subtree=False),
            SelectionEntry(docs_id=parent.id, subtree=True),
            SelectionEntry(docs_id=too_deep.id, subtree=True),
        ],
        limits=_limits(max_depth=3),
        known={doc.id: doc for doc in (parent, child, too_deep)},
    )

    assert result.items == [
        PlannedItem(child.id, None, 2, "A", None, 0, None),
        PlannedItem(parent.id, None, 1, "P", None, 1, None),
        PlannedItem(too_deep.id, None, 4, "Q", None, 2, "max_depth"),
        PlannedItem(grandchild.id, child.id, 3, "G", None, 3, None),
    ]
    assert result.more_skipped == 3
    assert docs.calls == [(parent.id, 1, 200), (child.id, 1, 200)]
