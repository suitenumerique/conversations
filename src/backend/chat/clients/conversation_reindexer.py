"""Chat-turn side of a conversation re-index.

The turn claims the conversation, picks the attachments to store and hands them
to `reindex_conversation_task`, then waits on its result. The slow part runs on
a Celery worker (see `chat.agent_rag.conversation_reindexing`), so it is bounded
by the task time limits and completes even if the client disconnects.
"""

import asyncio
import uuid
from datetime import timedelta
from typing import AsyncGenerator

from django.db.models import Q
from django.utils import timezone

import structlog
from celery.exceptions import TimeoutError as CeleryTimeoutError

from core.file_upload.enums import AttachmentStatus

from chat import models
from chat.agent_rag.conversation_reindexing import FAILED_RESULT
from chat.constants import (
    REINDEX_CLAIM_TTL_SECONDS,
    REINDEX_RESULT_TIMEOUT_SECONDS,
    TABULAR_MIME_TYPES,
    TEXT_MIME_PREFIX,
)
from chat.enums import CollectionIndexState
from chat.tasks import reindex_conversation_task
from chat.vercel_ai_sdk.core import events_v4

logger = structlog.get_logger(__name__)

CONCURRENT_REINDEX_RESULT = {
    "state": "error",
    "kind": "concurrent_reindex",
    "error": "Documents are currently being re-indexed. Please retry in a moment.",
}


def _busy_end() -> list[events_v4.Event]:
    """End the turn: the conversation is (still) being re-indexed.

    Always on a `document_parsing` call, never on `conversation_resume`: the UI
    opens its re-index error modal for any error there, whose copy says the
    assistant keeps going without the documents.
    """
    tool_call_id = str(uuid.uuid4())
    return [
        events_v4.ToolCallPart(tool_call_id=tool_call_id, tool_name="document_parsing", args={}),
        events_v4.ToolResultPart(tool_call_id=tool_call_id, result=dict(CONCURRENT_REINDEX_RESULT)),
        events_v4.FinishMessagePart(
            finish_reason=events_v4.FinishReason.ERROR,
            usage=events_v4.Usage(prompt_tokens=0, completion_tokens=0, co2_impact=0),
        ),
    ]


async def _claim(conversation: models.ChatConversation) -> bool:
    """Take the re-index claim: flip the row to INDEXING if nobody holds it.

    A claim older than the TTL belongs to a dead task and may be taken over.
    Known gap: a task started more than the TTL after its claim (worker
    backlog) is not dead, so it and the new claimer's task can both run.
    """
    now = timezone.now()
    stale_before = now - timedelta(seconds=REINDEX_CLAIM_TTL_SECONDS)
    return bool(
        await models.ChatConversation.objects.filter(
            Q(index_state__in=[CollectionIndexState.DEINDEXED, CollectionIndexState.ERROR])
            | Q(index_state=CollectionIndexState.INDEXING, updated_at__lt=stale_before),
            pk=conversation.pk,
        ).aupdate(index_state=CollectionIndexState.INDEXING, updated_at=now)
    )


async def _set_index_state(conversation, index_state):
    await models.ChatConversation.objects.filter(pk=conversation.pk).aupdate(
        index_state=index_state, updated_at=timezone.now()
    )


async def _release_claim(conversation) -> None:
    """Set a row still INDEXING to ERROR, so the next turn retries at once."""
    await models.ChatConversation.objects.filter(
        pk=conversation.pk, index_state=CollectionIndexState.INDEXING
    ).aupdate(index_state=CollectionIndexState.ERROR, updated_at=timezone.now())


async def _enqueue_rebuild(conversation, attachment_ids: list[str]):
    """Enqueue the rebuild task; None (claim released) when the broker refuses it."""
    # Publish, wait, revoke and forget are synchronous Redis round trips: run
    # them in threads to keep the event loop free for other streams.
    try:
        return await asyncio.to_thread(
            reindex_conversation_task.delay, str(conversation.pk), attachment_ids
        )
    except Exception:  # pylint: disable=broad-except
        # No task exists: release the claim so the next turn retries.
        logger.exception("reindex_enqueue_failed", conversation_id=conversation.pk)
        await _release_claim(conversation)
        return None


async def _best_effort(conversation, call) -> None:
    """Run a result cleanup call; a failure must not replace the turn outcome."""
    try:
        await asyncio.to_thread(call)
    except Exception:  # pylint: disable=broad-except
        logger.exception("reindex_result_cleanup_failed", conversation_id=conversation.pk)


async def _wait_for_rebuild(conversation, async_result) -> dict | None:
    """Wait for the rebuild task and return its tool result.

    None means the wait timed out and the task may still be running: the claim
    stays, and the caller ends the turn as busy.
    """
    try:
        return await asyncio.to_thread(async_result.get, timeout=REINDEX_RESULT_TIMEOUT_SECONDS)
    except CeleryTimeoutError:
        # Still queued: revoke so it doesn't run after the turn moved on. A
        # running task is not stopped by revoke; the hard time limit caps it.
        await _best_effort(conversation, async_result.revoke)
        logger.warning("reindex_result_timeout", conversation_id=conversation.pk)
        return None
    except Exception:  # pylint: disable=broad-except
        # The task reports its own errors: this is a worker killed (hard time
        # limit, memory) before it could, or the result backend failing.
        logger.exception("reindex_task_lost", conversation_id=conversation.pk)
        await _release_claim(conversation)
        return dict(FAILED_RESULT)
    finally:
        await _best_effort(conversation, async_result.forget)


async def reindex_conversation(
    conversation: models.ChatConversation,
    in_context_ids: set[str],
) -> AsyncGenerator[events_v4.Event, None]:
    """
    Re-index READY attachments not already inlined in the context window.

    Only `tool_call_only` attachments (too large for context) need to be in the
    vector store; `full-context` attachments are already readable by the model.

    Emits a ToolCallPart/ToolResultPart pair so the UI shows progress, and an
    error finish when the conversation is (still) being re-indexed elsewhere.
    """
    if not await _claim(conversation):
        for event in _busy_end():
            yield event
        return
    # Refresh: the in-memory object may have a stale collection_id (e.g. when reclaiming
    # a timed-out INDEXING row whose collection was already created by the previous attempt).
    await conversation.arefresh_from_db(fields=["collection_id", "index_state"])

    ready_attachments = [
        attachment
        async for attachment in models.ChatConversationAttachment.objects.filter(
            conversation=conversation,
            upload_state=AttachmentStatus.READY,
        )
    ]
    if not ready_attachments:
        await _set_index_state(conversation, CollectionIndexState.UNINDEXED)
        return

    attachment_ids = [
        str(a.id)
        for a in ready_attachments
        if a.content_type.startswith(TEXT_MIME_PREFIX)
        and a.content_type not in TABULAR_MIME_TYPES
        and str(a.id) not in in_context_ids
        and not a.is_indexed
    ]
    if not attachment_ids:
        await _set_index_state(
            conversation,
            CollectionIndexState.INDEXED
            if conversation.collection_id
            else CollectionIndexState.UNINDEXED,
        )
        return

    # Enqueue before the first event: a client gone at that event closes this
    # generator, and only an enqueued task ever releases the claim.
    async_result = await _enqueue_rebuild(conversation, attachment_ids)
    tool_call_id = str(uuid.uuid4())
    yield events_v4.ToolCallPart(
        tool_call_id=tool_call_id, tool_name="conversation_resume", args={}
    )
    if async_result is None:
        yield events_v4.ToolResultPart(tool_call_id=tool_call_id, result=dict(FAILED_RESULT))
        return

    result = await _wait_for_rebuild(conversation, async_result)
    if result is None:
        # Close the loader without an error, then end the turn as busy.
        yield events_v4.ToolResultPart(tool_call_id=tool_call_id, result={"state": "interrupted"})
        for event in _busy_end():
            yield event
        return
    yield events_v4.ToolResultPart(tool_call_id=tool_call_id, result=result)
