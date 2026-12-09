"""Plan which sub-pages of a Docs document an import brings in.

The plan walks Docs' ``children`` listings breadth-first, in Docs ``path``
order, and stops listing as soon as the import's page cap is reached: a tree of
a thousand pages costs a handful of Docs calls, not a full crawl.
"""

import dataclasses
import uuid
from collections import deque
from datetime import datetime
from typing import Protocol

from chat.docs_client import DocsChild, DocsChildrenPage

# Children read per Docs call while planning (Docs caps ``page_size`` at 200).
CRAWL_PAGE_SIZE = 200

SKIP_MAX_DEPTH = "max_depth"
SKIP_MAX_PAGES = "max_pages_per_import"


class ChildrenLister(Protocol):  # pylint: disable=too-few-public-methods
    """What the crawl needs from ``DocsClient``."""

    async def list_children(
        self, document_id: uuid.UUID, session, *, page: int = 1, page_size: int = 50
    ) -> DocsChildrenPage:
        """Return one page of the children of ``document_id``."""


class RequestBucket(Protocol):  # pylint: disable=too-few-public-methods
    """What the crawl needs from ``DocsRequestBucket``."""

    async def wait(self) -> None:
        """Return once a Docs request may be made."""


@dataclasses.dataclass(frozen=True)
class SelectionEntry:
    """A page the user picked: alone, or with its whole subtree."""

    docs_id: uuid.UUID
    subtree: bool


@dataclasses.dataclass(frozen=True)
class PlannedItem:  # pylint: disable=too-many-instance-attributes
    """A page of the import, in BFS order; ``skip_reason`` is set when it is cut.

    ``depth`` counts the levels below the pasted document (its children are 1).
    """

    docs_id: uuid.UUID
    parent_docs_id: uuid.UUID | None
    depth: int
    title: str
    docs_updated_at: datetime | None
    position: int
    skip_reason: str | None


@dataclasses.dataclass(frozen=True)
class CrawlResult:
    """The planned pages, and how many more exist but were never listed."""

    items: list[PlannedItem]
    more_skipped: int


@dataclasses.dataclass(frozen=True)
class _Node:
    """A page whose children are still to be listed.

    ``numchild`` is None when unknown (the root, or a selected page never listed).
    """

    docs_id: uuid.UUID
    depth: int
    numchild: int | None


class _Planner:
    """Accumulates the plan of one import, enforcing its caps."""

    def __init__(self, root_id: uuid.UUID, limits: dict):
        self.max_depth = limits["max_depth"]
        self.max_pages = limits["max_pages_per_import"]
        self.root_id = root_id
        # Planned pages by id, in BFS order (dicts keep insertion order).
        self.items: dict[uuid.UUID, PlannedItem] = {}
        # Pages whose children are queued for listing, tracked apart from planned
        # pages: a page picked alone may still need listing for a picked subtree.
        self.queued: set[uuid.UUID] = set()
        self.planned = 0
        self.more_skipped = 0

    @property
    def is_full(self) -> bool:
        """Whether the import holds as many pages as it may."""
        return self.planned >= self.max_pages

    def add(self, docs_id, parent_docs_id, depth, child: DocsChild | None) -> PlannedItem | None:
        """Plan one page, cut if over a cap; None if it is already planned."""
        if docs_id == self.root_id or docs_id in self.items:
            return None

        skip_reason = None
        if depth > self.max_depth:
            skip_reason = SKIP_MAX_DEPTH
        elif self.is_full:
            skip_reason = SKIP_MAX_PAGES
        else:
            self.planned += 1

        item = PlannedItem(
            docs_id=docs_id,
            parent_docs_id=parent_docs_id,
            depth=depth,
            title=child.title if child else "",
            docs_updated_at=child.updated_at if child else None,
            position=len(self.items),
            skip_reason=skip_reason,
        )
        self.items[docs_id] = item
        return item

    def node(self, docs_id: uuid.UUID, depth: int, numchild: int | None) -> _Node:
        """Return a page to list, remembering it is queued."""
        self.queued.add(docs_id)
        return _Node(docs_id, depth, numchild)

    def add_listed(self, child: DocsChild, parent: _Node) -> _Node | None:
        """Plan a listed page; return it as a node to list when it has children to plan."""
        item = self.add(child.id, parent.docs_id, parent.depth + 1, child)
        if item is None:
            # Planned before (picked on its own): its subtree belongs to this one too.
            item = self.items.get(child.id)
            if item is None or item.skip_reason or child.id in self.queued:
                return None
        if not child.numchild:
            return None
        if item.skip_reason:
            self.more_skipped += child.numchild
            return None
        return self.node(child.id, item.depth, child.numchild)

    def should_list(self, node: _Node) -> bool:
        """Whether to list the children of ``node``; if not, count them as left out."""
        if self.is_full or node.depth >= self.max_depth:
            self.more_skipped += node.numchild or 0
            return False
        return True


def _relative_depths(known: dict[uuid.UUID, DocsChild]) -> dict[uuid.UUID, int]:
    """Map known pages to their depth below the pasted document.

    Docs reports absolute depths. Listings always start at the pasted document,
    so the shallowest known page is one of its children (relative depth 1).
    """
    if not known:
        return {}
    offset = min(child.depth for child in known.values()) - 1
    return {docs_id: child.depth - offset for docs_id, child in known.items()}


async def _list_node(client, session, bucket, planner: _Planner, node: _Node) -> list[_Node]:
    """Plan the children of ``node``, page by page; return those to list next."""
    to_list = []
    page = 1
    while True:
        await bucket.wait()
        children_page = await client.list_children(
            node.docs_id, session, page=page, page_size=CRAWL_PAGE_SIZE
        )
        for child in children_page.results:
            if next_node := planner.add_listed(child, node):
                to_list.append(next_node)
        if children_page.next_page is None:
            return to_list
        if planner.is_full:
            planner.more_skipped += max(0, children_page.count - page * CRAWL_PAGE_SIZE)
            return to_list
        page = children_page.next_page


async def plan_import(  # noqa: PLR0913  # pylint: disable=too-many-arguments
    client: ChildrenLister,
    session,
    bucket: RequestBucket,
    *,
    root_id: uuid.UUID,
    mode: str,
    selection: list[SelectionEntry],
    limits: dict,
    known: dict[uuid.UUID, DocsChild] | None = None,
) -> CrawlResult:
    """Plan the pages of an import, breadth-first, within ``limits``.

    ``mode="all"`` walks the whole tree under ``root_id``. ``mode="explicit"``
    plans each selected page as-is, then walks the subtree of the entries with
    ``subtree=True``. ``known`` holds the pages already listed for the user
    (panel or model listing): they give titles and depths without a Docs call.

    Each Docs call waits on ``bucket`` first. Leaves are never listed, nor pages
    at ``max_depth``, nor anything once ``max_pages_per_import`` pages are
    planned: the pages left out that way count in ``more_skipped``.
    """
    known = known or {}
    planner = _Planner(root_id, limits)
    queue: deque[_Node] = deque()

    if mode == "all":
        queue.append(_Node(root_id, depth=0, numchild=None))
    else:
        depths = _relative_depths(known)
        for entry in selection:
            child = known.get(entry.docs_id)
            item = planner.add(entry.docs_id, None, depths.get(entry.docs_id, 1), child)
            numchild = child.numchild if child else None
            if not (item and entry.subtree and numchild != 0):
                continue
            if item.skip_reason:
                planner.more_skipped += numchild or 0
            else:
                queue.append(planner.node(entry.docs_id, item.depth, numchild))

    while queue:
        node = queue.popleft()
        if planner.should_list(node):
            queue.extend(await _list_node(client, session, bucket, planner, node))

    return CrawlResult(items=list(planner.items.values()), more_skipped=planner.more_skipped)
