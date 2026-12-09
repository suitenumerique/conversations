"""Tests for the state machine of a Docs sub-pages import item."""

import pytest
from asgiref.sync import sync_to_async

from chat.docs_client import DocsFetchFailure
from chat.docs_subpages import states
from chat.factories import DocsImportItemFactory
from chat.models import LOADING_ITEM_STATES, TERMINAL_ITEM_STATES, DocsImportItem

pytestmark = pytest.mark.django_db

ItemState = DocsImportItem.ItemState


def test_every_state_has_its_transitions():
    """Every stored state is listed, terminal or not."""
    assert set(states.ALLOWED) == set(ItemState)


def test_happy_path_transitions():
    """selected → fetching → indexing → ready is allowed and saved."""
    item = DocsImportItemFactory(state=ItemState.SELECTED)

    for state in (ItemState.FETCHING, ItemState.INDEXING, ItemState.READY):
        states.transition(item, state)

    item.refresh_from_db()
    assert item.state == ItemState.READY
    assert item.failure_reason == ""


def test_transition_rejects_ready_to_selected():
    """A ready page is never queued again: Refresh goes through fetching."""
    item = DocsImportItemFactory(state=ItemState.READY)

    with pytest.raises(states.InvalidTransition):
        states.transition(item, ItemState.SELECTED)

    item.refresh_from_db()
    assert item.state == ItemState.READY


@pytest.mark.parametrize("failed", [ItemState.FAILED_UNAVAILABLE, ItemState.FAILED_UNAUTHENTICATED])
def test_retry_allows_failed_to_selected(failed):
    """Retry re-queues a failed page and clears its reason."""
    item = DocsImportItemFactory(state=failed, failure_reason="docs_unavailable")

    states.transition(item, ItemState.SELECTED)

    item.refresh_from_db()
    assert item.state == ItemState.SELECTED
    assert item.failure_reason == ""


@pytest.mark.parametrize(
    "final",
    [ItemState.FORBIDDEN, ItemState.NOT_FOUND, ItemState.TOO_LARGE, ItemState.EMPTY],
)
def test_definitive_failures_are_final(final):
    """A page Docs refused for good cannot be retried."""
    assert states.ALLOWED[final] == frozenset()


def test_refresh_allows_ready_to_fetching():
    """Refresh re-fetches a ready page, its snapshot kept until replaced."""
    assert ItemState.FETCHING in states.ALLOWED[ItemState.READY]


@pytest.mark.parametrize("state", sorted(LOADING_ITEM_STATES))
def test_cancel_skips_any_loading_state(state):
    """Cancelling skips any page not yet settled."""
    item = DocsImportItemFactory(state=state)

    states.transition(item, ItemState.SKIPPED, "cancelled")

    item.refresh_from_db()
    assert item.state == ItemState.SKIPPED
    assert item.failure_reason == "cancelled"


def test_terminal_states_never_go_back_to_loading_except_retry_and_refresh():
    """Only failed (Retry) and ready (Refresh) leave a terminal state."""
    leaving = {state for state in TERMINAL_ITEM_STATES if states.ALLOWED[state]}
    assert leaving == {
        ItemState.READY,
        ItemState.FAILED_UNAVAILABLE,
        ItemState.FAILED_UNAUTHENTICATED,
    }


@pytest.mark.parametrize(
    ("failure", "state"),
    [
        (DocsFetchFailure.UNAUTHENTICATED, ItemState.FAILED_UNAUTHENTICATED),
        (DocsFetchFailure.FORBIDDEN, ItemState.FORBIDDEN),
        (DocsFetchFailure.NOT_FOUND, ItemState.NOT_FOUND),
        (DocsFetchFailure.TOO_LARGE, ItemState.TOO_LARGE),
        (DocsFetchFailure.EMPTY, ItemState.EMPTY),
        (DocsFetchFailure.UNAVAILABLE, ItemState.FAILED_UNAVAILABLE),
        (DocsFetchFailure.RATE_LIMITED, ItemState.FAILED_UNAVAILABLE),
        (DocsFetchFailure.STORAGE_FAILED, ItemState.FAILED_UNAVAILABLE),
    ],
)
def test_failure_state(failure, state):
    """Each Docs failure lands in the state the user sees."""
    assert states.FAILURE_STATE[failure] == state


@pytest.mark.asyncio
@pytest.mark.django_db(transaction=True)
async def test_atransition_saves():
    """The async variant validates and saves the same way."""
    item = await sync_to_async(DocsImportItemFactory)(state=ItemState.SELECTED)

    await states.atransition(item, ItemState.FETCHING)

    await item.arefresh_from_db()
    assert item.state == ItemState.FETCHING
