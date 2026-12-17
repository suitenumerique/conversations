"""The states a Docs sub-page goes through, and the moves allowed between them.

```
proposed ──(confirm)──► selected ──► fetching ──► indexing ──► ready
                           │            ├─► forbidden / not_found / too_large / empty
                           │            └─► failed_unavailable / failed_unauthenticated
                           │                        └──(Retry)──► selected
                           └──(reused snapshot)──► ready
any loading state ──(cap reached / cancel)──► skipped
ready ──(Refresh)──► fetching (old snapshot kept until the new one is ready)
```
"""

from django.utils import timezone

from chat.docs_client import DocsFetchFailure
from chat.models import DocsImportItem

ItemState = DocsImportItem.ItemState

_FETCH_OUTCOMES = frozenset(
    {
        ItemState.FORBIDDEN,
        ItemState.NOT_FOUND,
        ItemState.TOO_LARGE,
        ItemState.EMPTY,
        ItemState.FAILED_UNAVAILABLE,
        ItemState.FAILED_UNAUTHENTICATED,
    }
)

ALLOWED: dict[str, frozenset[str]] = {
    ItemState.PROPOSED: frozenset({ItemState.SELECTED, ItemState.SKIPPED}),
    # A page already ready in another import of the conversation is reused as is.
    ItemState.SELECTED: frozenset({ItemState.FETCHING, ItemState.READY, ItemState.SKIPPED})
    | _FETCH_OUTCOMES,
    ItemState.FETCHING: frozenset({ItemState.INDEXING, ItemState.SKIPPED}) | _FETCH_OUTCOMES,
    ItemState.INDEXING: frozenset(
        {ItemState.READY, ItemState.FAILED_UNAVAILABLE, ItemState.SKIPPED}
    ),
    ItemState.READY: frozenset({ItemState.FETCHING}),
    ItemState.FAILED_UNAVAILABLE: frozenset({ItemState.SELECTED}),
    ItemState.FAILED_UNAUTHENTICATED: frozenset({ItemState.SELECTED}),
    ItemState.FORBIDDEN: frozenset(),
    ItemState.NOT_FOUND: frozenset(),
    ItemState.TOO_LARGE: frozenset(),
    ItemState.EMPTY: frozenset(),
    ItemState.SKIPPED: frozenset(),
}

FAILURE_STATE: dict[DocsFetchFailure, str] = {
    DocsFetchFailure.UNAUTHENTICATED: ItemState.FAILED_UNAUTHENTICATED,
    DocsFetchFailure.FORBIDDEN: ItemState.FORBIDDEN,
    DocsFetchFailure.NOT_FOUND: ItemState.NOT_FOUND,
    DocsFetchFailure.TOO_LARGE: ItemState.TOO_LARGE,
    DocsFetchFailure.EMPTY: ItemState.EMPTY,
    DocsFetchFailure.UNAVAILABLE: ItemState.FAILED_UNAVAILABLE,
    DocsFetchFailure.RATE_LIMITED: ItemState.FAILED_UNAVAILABLE,
    DocsFetchFailure.STORAGE_FAILED: ItemState.FAILED_UNAVAILABLE,
}


class InvalidTransition(Exception):
    """The item cannot move from its current state to the requested one."""


class StaleItem(Exception):
    """The item was deleted, or its state changed elsewhere (a cancel, a Retry)."""


def _check(item: DocsImportItem, to: str) -> None:
    if to not in ALLOWED[item.state]:
        raise InvalidTransition(f"{item.state} → {to}")


def _values(to: str, reason: str, fields: dict) -> dict:
    """Return the columns a transition writes."""
    return {"state": to, "failure_reason": reason, "updated_at": timezone.now(), **fields}


def _set(item: DocsImportItem, values: dict) -> None:
    for name, value in values.items():
        setattr(item, name, value)


def transition(item: DocsImportItem, to: str, reason: str = "", **fields) -> None:
    """Move ``item`` to ``to``, saving its reason and ``fields``.

    The row is written only if it still holds the state ``item`` was read in, so a
    cancel or a delete made meanwhile is never overwritten.

    Raises:
        InvalidTransition: the move is not in ``ALLOWED``.
        StaleItem: the row is gone or no longer in the state ``item`` holds.
    """
    _check(item, to)
    values = _values(to, reason, fields)
    if not DocsImportItem.objects.filter(pk=item.pk, state=item.state).update(**values):
        raise StaleItem(item.pk)
    _set(item, values)


async def atransition(item: DocsImportItem, to: str, reason: str = "", **fields) -> None:
    """Async ``transition``."""
    _check(item, to)
    values = _values(to, reason, fields)
    if not await DocsImportItem.objects.filter(pk=item.pk, state=item.state).aupdate(**values):
        raise StaleItem(item.pk)
    _set(item, values)
