# pylint: disable=too-many-lines
"""
Pydantic-AI based AIAgentService.

This file replaces the previous OpenAI-specific client with a Pydantic-AI
implementation while keeping the *exact* same public API so that no
changes are needed in views.py or tests.

## High-Level Flow

1. **Initialization**: `AIAgentService` is created with a conversation and user.
   Feature flags, model config, and the conversation agent are set up.
   If the conversation belongs to a project with custom LLM instructions,
   they are injected as a dynamic agent instruction.

2. **Streaming Entry Point**: `stream_data()` is called with the new user message.
   It wraps the async generator for sync consumption.

3. **Agent Execution** (`_run_agent`):
   a. Validate the message is from the user
   b. Setup Langfuse tracing (if enabled)
   c. Prepare agent run (load history, process URLs, extract prompt/attachments)
   d. Handle input documents (parse, store in RAG, emit progress events)
   e. Configure tools (web search, RAG search, summarization)
   f. Run the Pydantic-AI agent iteration loop
   g. Process each node type (user prompt, model request, tool calls, end)
   h. Finalize (save conversation, generate title, emit finish events)

## Document Handling Flow

Documents attached to messages go through several stages:

1. **Upload** : Files are uploaded to object storage with keys
   like `{conversation_pk}/attachments/{filename}`. URLs use `/media-key/` prefix.

2. **Extraction** (`chat.turn.prompt.split_prompt`): Documents are extracted from the UIMessage
   and separated from images. Audio/video attachments are rejected.

3. **Parsing** (`_handle_input_documents` → `_parse_input_documents`):
   - Validates document URLs belong to the conversation (security check)
   - Creates a vector store collection if none exists
   - For each document:
     - Enqueues the parse + vector-store step on a Celery worker and blocks
       on the result (the worker reads the file from object storage by key)
     - Creates a markdown attachment for non-text files
   - Emits tool call events so the UI shows parsing progress

4. **RAG Search** (`_setup_rag_tools`): When documents exist, the agent gets:
   - `document_rag_search` tool: Semantic search over document chunks
   - `summarize` tool: Full document summarization
   - Instructions informing the model that documents are available

## Streaming Architecture

Events flow through several layers:

    _run_agent (yields v4 events)
        ↓
    _stream_content (translates to v5, applies encoder)
        ↓
    stream_data_async
        ↓
    stream_data (sync wrapper)

`chat.turn.event_mapper.TurnEventMapper` maps the agent's nodes to v4 events.
Its `StreamingState` tracks mutable state across the streaming process:
- `tool_is_streaming`: Prevents duplicate tool call events when streaming deltas
- `ui_sources`: Collects source citations from tool results

## Stop Mechanism

Users can cancel streaming via `stop_streaming()`, which sets a cache key.
The `_agent_stop_streaming()` method checks this key periodically (every 2s)
and raises `StreamCancelException` to abort the generator.
"""

import asyncio
import dataclasses
import functools
import hashlib
import json
import time
import uuid
from collections.abc import Collection
from contextlib import AsyncExitStack, ExitStack, suppress
from typing import AsyncGenerator, List, Optional

from django.conf import settings
from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.core.files.storage import default_storage
from django.db import transaction
from django.utils.module_loading import import_string
from django.utils.translation import gettext_lazy as _

import structlog
from asgiref.sync import sync_to_async
from celery.exceptions import TimeoutError as CeleryTimeoutError
from langfuse import get_client, propagate_attributes
from pydantic_ai import InstrumentationSettings, RunContext
from pydantic_ai.capabilities import Hooks, Instrumentation, ProcessHistory
from pydantic_ai.exceptions import ModelAPIError, ModelHTTPError, UnexpectedModelBehavior
from pydantic_ai.messages import (
    BinaryContent,
    DocumentUrl,
    FinishReason,
    ModelMessage,
    ModelRequest,
    ModelResponse,
    TextPart,
    ToolReturn,
)
from pydantic_ai.settings import ModelSettings

from core import instrumentation
from core.analytics import acapture_event
from core.feature_flags.helpers import is_feature_enabled
from core.log_fields import safe_error_fields

from chat import models
from chat.agents.base import get_max_output_tokens
from chat.agents.conversation import ConversationAgent
from chat.agents.history_processors import (
    SUMMARY_SYSTEM_PREFIX,
    SummarizationRequiredError,
    build_active_history,
    cap_images,
    resolve_conversation_budget,
    safe_clean_tool_history,
    should_generate_conversation_summary,
)
from chat.ai_sdk_types import (
    SourceUrlUIPart,
    UIMessage,
)
from chat.clients.async_to_sync import convert_async_generator_to_sync
from chat.clients.conversation_reindexer import reindex_conversation
from chat.clients.error_classification import (
    EXPECTED_LLM_STATUS_CODES,
    MODEL_TOO_MANY_IMAGES,
    resolve_llm_error_code,
    resolve_rag_error_code,
)
from chat.clients.exceptions import StreamCancelException
from chat.clients.schema import (
    ContextDeps,
    DocumentParsingResult,
    ImagePostRunActions,
    PreparedHistory,
)
from chat.connectors.registry import turn_connectors
from chat.connectors.runtime import enter_mcp_toolsets
from chat.connectors.turn import UserConnector
from chat.constants import (
    ACCESS_FULL_CONTEXT,
    HISTORY_SUMMARY_CLAIM_DEAD_GRACE_SECONDS,
    HISTORY_SUMMARY_POLL_INTERVAL_SECONDS,
    MARKDOWN_MIME_TYPE,
    SUMMARIZATION_ENQUEUE_CLAIM_GRACE_SECONDS,
    TABULAR_MIME_TYPES,
    TEXT_MIME_PREFIX,
)
from chat.docs_client import docs_document_url, extract_docs_document_ids
from chat.docs_snapshots import (
    delete_replaced_snapshots,
    discard_snapshots,
    limit_docs_links,
    store_docs_snapshots,
)
from chat.document_context_builder import (
    DocumentsListing,
    build_documents_listing,
    render_listing,
)
from chat.enums import CollectionIndexState
from chat.llm_configuration import get_model_configuration
from chat.rate_limiting import get_cooldown_remaining
from chat.stream_chunks import persist as persist_leftover_chunks
from chat.tasks import index_conversation_document_task, summarize_conversation_history
from chat.tools.calculate import calculate_expression
from chat.tools.descriptions import (
    CALCULATE_SYSTEM_PROMPT,
    CALCULATE_TOOL_DESCRIPTION,
    DESCRIBE_TABLES_TOOL_DESCRIPTION,
    DOCUMENT_SUMMARIZE_PROJECT_TOOL_DESCRIPTION,
    DOCUMENT_SUMMARIZE_SYSTEM_PROMPT,
    DOCUMENT_SUMMARIZE_TOOL_DESCRIPTION,
    GENERATE_PRESENTATION_TOOL_DESCRIPTION,
    QUERY_TABLE_TOOL_DESCRIPTION,
    SELF_DOCUMENTATION_SYSTEM_PROMPT,
    SELF_DOCUMENTATION_TOOL_DESCRIPTION,
    TABULAR_SYSTEM_PROMPT,
    UPDATE_PRESENTATION_TOOL_DESCRIPTION,
    WEB_SEARCH_TOOL_DESCRIPTION,
)
from chat.tools.document_generic_search_rag import add_document_rag_search_tool_from_setting
from chat.tools.document_search_rag import add_document_rag_search_tool
from chat.tools.document_summarize import document_summarize, document_summarize_project
from chat.tools.generate_presentation import generate_presentation, update_presentation
from chat.tools.self_documentation import build_self_documentation_payload
from chat.tools.tabular import describe_tables, query_table
from chat.tools.utils import soft_fail_last_invalid_tool_call
from chat.turn.event_mapper import TurnEventMapper, connector_unavailable_notice
from chat.turn.persistence import (
    generate_title_if_needed,
    prepare_update_conversation,
    truncation_annotation,
)
from chat.turn.prompt import (
    TurnInputs,
    append_filler_after_dangling_request,
    prepare_turn_inputs,
)
from chat.turn.trail import TurnTrail
from chat.turn.usage import AgentUsage, TokenMeter
from chat.vercel_ai_sdk.core import events_v4, events_v5
from chat.vercel_ai_sdk.encoder import CURRENT_EVENT_ENCODER_VERSION, EventEncoder
from chat.vercel_ai_sdk.encoder.encoder import DONE_FRAME
from chat.vercel_ai_sdk.encoder.v4_to_v5 import V4ToV5Translator

# Keep at the top of the file to avoid mocking issues
document_store_backend = import_string(settings.RAG_DOCUMENT_SEARCH_BACKEND)

logger = structlog.get_logger(__name__)

# Every line tracing one turn goes to this logger rather than the module's, so
# following a cycle is one filter (`chat.turn`) across the four modules that
# take part in it, and its level can be raised or lowered on its own.
turn_logger = structlog.get_logger("chat.turn")

User = get_user_model()

CACHE_TIMEOUT = 30 * 60  # 30 minutes timeout
DOCUMENT_URL_PREFIX = "/media-key/"


def _is_error_finish(event) -> bool:
    """True for the finish frame a phase ends on when it has failed."""
    return (
        isinstance(event, events_v4.FinishMessagePart)
        and event.finish_reason == events_v4.FinishReason.ERROR
    )


# The finish_reason pydantic-ai reports when generation was cut off by the output
# token limit (one of the pydantic_ai.messages.FinishReason literal values).
LENGTH_FINISH_REASON: FinishReason = "length"


def _keep_truncated_text(messages: list[ModelMessage]) -> list[ModelMessage]:
    """Strip the response cut off at the token limit down to the text it wrote.

    Its tool calls never ran (one has incomplete arguments) and a thinking-only
    response carries nothing to show. Sending either back in the next turn's
    history would leave a tool call without its return, or an empty assistant
    message, both of which providers reject. Dropped entirely when no text is left.
    Pydantic AI may leave an empty request after it, from the retry it gave up on.
    """
    while messages and isinstance(messages[-1], ModelRequest) and not messages[-1].parts:
        messages = messages[:-1]
    *_earlier, _truncated = messages
    if not isinstance(_truncated, ModelResponse):
        return messages
    _text_parts = [part for part in _truncated.parts if isinstance(part, TextPart) and part.content]
    if not _text_parts:
        return _earlier
    return [*_earlier, dataclasses.replace(_truncated, parts=_text_parts)]


class AIAgentService:  # pylint: disable=too-many-instance-attributes
    """Service class for AI-related operations (Pydantic-AI edition)."""

    # Finish reason of the last model response, recorded by the truncation hook.
    _last_finish_reason: FinishReason | None = None

    def __init__(  # pylint: disable=too-many-arguments,too-many-positional-arguments  # noqa: PLR0913
        self,
        conversation: models.ChatConversation,
        user,
        session=None,
        model_hrid=None,
        language=None,
        *,
        trace_id=None,
    ):
        """
        Initialize the AI agent service.

        Args:
            conversation: The chat conversation instance
            user: The authenticated user instance, only used for dynamic feature flags
            trace_id: The Langfuse trace id of the turn, Langfuse generates one if None
        """
        self.conversation = conversation
        self.user = user  # authenticated user only
        self.model_hrid = model_hrid or settings.LLM_DEFAULT_MODEL_HRID  # HRID of the model to use
        self.model_configuration = get_model_configuration(self.model_hrid)
        self.language = language  # might be None
        self._last_stop_check = 0
        self._turn_started_at = 0.0
        # Per-turn chunk state, replaced by _clean at the start of every stream.
        self._trail = TurnTrail(conversation, log=self._turn_log)
        # Docs documents read before the run: sources no tool result reports.
        self._docs_link_sources: List[SourceUrlUIPart] = []

        self._langfuse_available = settings.LANGFUSE_ENABLED
        self._store_analytics = self._langfuse_available and user.allow_conversation_analytics
        self._langfuse_span = None
        self._trace_id = trace_id
        self.event_encoder = EventEncoder(CURRENT_EVENT_ENCODER_VERSION)
        # Id of the assistant message of the current stream, announced to the
        # client in the `start` frame and persisted with the message. Set per
        # stream by _stream_content.
        self._model_response_message_id: str | None = None

        self._support_streaming = True
        if (streaming := self.model_configuration.supports_streaming) is not None:
            self._support_streaming = streaming

        self._init_feature_flags()
        self._connectors = turn_connectors(self.user, conversation.pk)
        self._fake_streaming_delay = settings.FAKE_STREAMING_DELAY

        self._context_deps = ContextDeps(
            conversation=conversation,
            user=user,
            session=session,
            web_search_enabled=self._is_web_search_enabled and self._is_smart_search_enabled,
            language=self.language,
        )
        self._web_search_tool_registered = False
        self._self_documentation_tool_registered = False
        self._calculator_tool_registered = False
        self._history_summary = conversation.history_summary.strip() or None
        self._history_summary_checkpoint = max(conversation.history_summary_checkpoint, 0)
        self._presentation_tool_registered = False

        _capabilities: list = [ProcessHistory(safe_clean_tool_history)]
        if self._langfuse_available:
            _capabilities.append(
                Instrumentation(
                    settings=InstrumentationSettings(
                        include_binary_content=self._store_analytics,
                        include_content=self._store_analytics,
                        # Pin the OpenTelemetry schema pydantic-ai emitted before 2.x
                        # (default is now version 5 with `gen_ai.aggregated_usage.*`
                        # attribute names). Keeps existing Langfuse dashboards working;
                        # moving to the newer schema is a separate, deliberate change.
                        version=2,
                        use_aggregated_usage_attribute_names=False,
                    )
                )
            )
        self.conversation_agent = ConversationAgent(
            model_hrid=self.model_hrid,
            language=self.language,
            capabilities=_capabilities
            + [self._build_truncation_hooks(), self._build_image_cap_hooks()],
            deps_type=ContextDeps,
        )
        # Per-turn token charge, replaced by _clean at the start of every stream.
        self._meter = TokenMeter(user.pk, self.conversation_agent.configuration)
        add_document_rag_search_tool_from_setting(self.conversation_agent, self.user)
        self._conversation_message_token_budget = resolve_conversation_budget(
            self.model_configuration
        )

        # Inject project-level custom instructions if the conversation belongs to a project
        llm_user_instructions = (
            conversation.project.llm_instructions.strip()
            if conversation.project_id is not None
            else ""
        )
        if llm_user_instructions:

            @self.conversation_agent.instructions
            def project_instructions() -> str:
                """Inject the project's custom user instructions."""
                return llm_user_instructions

        @self.conversation_agent.instructions
        def history_summary_instructions() -> str:
            """Inject the stored conversation summary as context-only instructions."""
            if not self._history_summary:
                return ""
            return f"{SUMMARY_SYSTEM_PREFIX}{self._history_summary.strip()}"

    def _init_feature_flags(self) -> None:
        """Evaluate the user's feature flags once, when the service is built."""
        self._is_document_upload_enabled = is_feature_enabled(self.user, "document_upload")
        self._is_web_search_enabled = is_feature_enabled(self.user, "web_search")
        self._is_presentation_generation_enabled = is_feature_enabled(
            self.user, "presentation_generation"
        )
        self._is_docs_link_fetching_enabled = (
            bool(settings.DOCS_BASE_URL)
            and self._is_document_upload_enabled
            and is_feature_enabled(self.user, "docs_link_fetching")
        )
        self._is_smart_search_enabled = self.user.allow_smart_web_search

    def _turn_log(self, event: str, **fields) -> None:
        """Log one step of the turn, stamped with how far into it we are.

        The turn is the unit worth following in the logs: a request arrives, a
        question is stored, output is appended as it comes, and the turn either
        lands or leaves its chunks behind. Every line carries the conversation
        and the elapsed seconds so one cycle reads top to bottom.
        """
        elapsed = time.monotonic() - self._turn_started_at if self._turn_started_at else 0.0
        turn_logger.info(
            event, conversation_id=self.conversation.pk, elapsed_s=round(elapsed, 1), **fields
        )

    @property
    def _stop_cache_key(self):
        """Cache key holding the stop signal for this conversation's stream."""
        return f"streaming:stop:{self.conversation.pk}"

    # --------------------------------------------------------------------- #
    # Public streaming API (unchanged signatures)
    # --------------------------------------------------------------------- #

    def stream_data(
        self,
        user_message: UIMessage,
        force_web_search: bool = False,
        force_connectors: Collection[str] = (),
    ):
        """Return Vercel-AI-SDK formatted events."""
        return convert_async_generator_to_sync(
            self.stream_data_async(user_message, force_web_search, force_connectors)
        )

    def stop_streaming(self):
        """
        Stop the current streaming operation.

        This method is a placeholder for stopping the streaming operation.
        """
        logger.info("stream_stop_requested", conversation_id=self.conversation.id)
        cache.set(self._stop_cache_key, "1", timeout=CACHE_TIMEOUT)

    # --------------------------------------------------------------------- #
    # Async internals
    # --------------------------------------------------------------------- #

    async def beat(self) -> None:
        """Keepalive hook: append a beat row to the current turn's trail.

        Bound by the view before the stream starts, so it looks the trail up on
        every call rather than holding the one in place at the time.
        """
        await self._trail.beat()

    def beat_sync(self) -> None:
        """`beat`, for the WSGI path, where the keepalive loop is not async."""
        self._trail.beat_sync()

    def _new_model_response_message_id(self) -> str:
        """Build the id of the assistant message about to be streamed.

        Prefixed with the Langfuse trace id when tracing is on: the frontend
        keys its feedback buttons on that prefix to score the exact trace. The
        id is minted at stream start because v5 pins the message identity on the
        `start` frame — changing it mid-stream would fork the message in two.
        """
        if not self._langfuse_available:
            return str(uuid.uuid4())
        trace_id = get_client().get_current_trace_id()
        if not trace_id:
            # No active trace: a `trace-None` id would make the frontend offer
            # feedback buttons that score a trace which does not exist.
            return str(uuid.uuid4())
        return f"trace-{trace_id}"

    async def _stream_content(  # noqa: PLR0912, PLR0915  # pylint: disable=too-many-branches,too-many-statements
        self,
        user_message: UIMessage,
        force_web_search: bool = False,
        force_connectors: Collection[str] = (),
    ):
        """Stream the agent run as a Vercel AI SDK UI message stream."""
        await self._clean()
        translator = V4ToV5Translator()
        with ExitStack() as stack:
            observed_stream = stack.enter_context(instrumentation.chat_stream(self.model_hrid))
            if self._langfuse_available:
                stack.enter_context(
                    propagate_attributes(
                        user_id=str(self.user.sub),
                        session_id=str(self.conversation.pk),
                        metadata={
                            "user_fqdn": self.user.email.split("@")[-1],
                        },
                    )
                )
                self._langfuse_span = stack.enter_context(
                    get_client().start_as_current_observation(
                        name="conversation",
                        as_type="span",
                        trace_context={"trace_id": self._trace_id} if self._trace_id else None,
                    )
                )

            self._model_response_message_id = self._new_model_response_message_id()
            self._trail.message_id = self._model_response_message_id
            # Every later line of the turn, whatever module writes it, names the answer
            structlog.contextvars.bind_contextvars(message_id=self._model_response_message_id)
            self._turn_log("stream_opened")
            yield self.event_encoder.encode(
                events_v5.MessageStartEvent(messageId=self._model_response_message_id)
            )

            try:
                async for event in self._run_agent(
                    user_message, force_web_search, force_connectors
                ):
                    for translated in translator.translate(event):
                        yield self.event_encoder.encode(translated)
            except ModelHTTPError as exc:
                error_code = resolve_llm_error_code(exc.status_code, exc.body)
                if error_code is None:
                    raise
                log = (
                    logger.warning if exc.status_code in EXPECTED_LLM_STATUS_CODES else logger.error
                )
                # Not the message: it carries the provider's response body.
                log(
                    "llm_http_error",
                    status_code=exc.status_code,
                    conversation_id=self.conversation.pk,
                )
                observed_stream.outcome = error_code
                if error_code == MODEL_TOO_MANY_IMAGES:
                    await self._trail.drop_question_images()
                error_event = events_v4.ErrorPart(error=error_code)
                for translated in translator.translate(error_event):
                    yield self.event_encoder.encode(translated)
            except ModelAPIError as exc:
                logger.warning(
                    "llm_connection_error",
                    conversation_id=self.conversation.pk,
                    **safe_error_fields(exc),
                )
                observed_stream.outcome = "model_connection_error"
                error_event = events_v4.ErrorPart(error="model_connection_error")
                for translated in translator.translate(error_event):
                    yield self.event_encoder.encode(translated)
            except SummarizationRequiredError as exc:
                logger.error(
                    "history_summary_required_failed",
                    conversation_id=self.conversation.pk,
                    error=str(exc),
                )
                observed_stream.outcome = "summarization_failed"
                error_event = events_v4.ErrorPart(error="summarization_failed")
                for translated in translator.translate(error_event):
                    yield self.event_encoder.encode(translated)

            except StreamCancelException:
                # The user pressed stop. The chunks written so far are the
                # answer, so there is nothing to report as an error. Caught
                # here because only the WSGI wrapper handles it; under ASGI it
                # would escape mid-response. Falling through closes the stream
                # with the same flush and DONE frame as a normal end.
                self._turn_log("turn_stopped_by_user")
                observed_stream.outcome = "cancelled"

            except asyncio.CancelledError:
                # Something cancelled the turn where it stood, so it never
                # reaches the filing below. A reader leaving is no longer one of
                # those things: `stream_with_keepalive_async` leaves the turn
                # running when its reader goes, which is what lets a refreshed
                # page pick the answer back up. What is left here is the turn
                # being torn down from outside, a process going down being the
                # ordinary case. Waiting for the liveness window to notice is
                # not good enough: a question asked in the meantime lands first,
                # and folding this turn afterwards leaves the two exchanges
                # stored in the wrong order for good.
                #
                # Shielded because this is a database write inside a task that
                # is being torn down. If even the shield is cut, the write is
                # already under way and finishes on its own; what must not
                # happen is swallowing the cancellation, so it is re-raised.
                #
                # GeneratorExit is deliberately not caught: it means the
                # generator is being closed, and the agent run's own cancel
                # scopes are torn down with it, so nothing can be awaited to
                # file anything. That path keeps the liveness window, as does a
                # turn whose process dies outright.
                self._turn_log("turn_cancelled")
                if not self._trail.landed:
                    self._trail.landed = True
                    with suppress(asyncio.CancelledError):
                        await asyncio.shield(self._trail.file())
                raise

            if not self._trail.landed:
                # Stop, a handled provider error, an early return: the turn is
                # over and the code is still running, so file it here rather
                # than leave it to be found after the liveness window, which
                # would land it after whatever turn comes next. Marked landed
                # first so the keepalive stops writing into a trail that is
                # being filed.
                self._trail.landed = True
                await self._trail.file()

            self._turn_log(
                "stream_closed",
                text_rows=self._trail.text_rows,
                snapshot_rows=self._trail.snapshot_rows,
            )
            for translated in translator.flush():
                yield self.event_encoder.encode(translated)
            yield DONE_FRAME

    async def stream_data_async(
        self,
        user_message: UIMessage,
        force_web_search: bool = False,
        force_connectors: Collection[str] = (),
    ):
        """Return Vercel-AI-SDK formatted events."""

        async for chunk in self._stream_content(user_message, force_web_search, force_connectors):
            yield chunk

    async def _agent_stop_streaming(self, force_cache_check: Optional[bool] = False) -> None:
        """Check if the agent should stop streaming."""
        now = time.time()  # Current time in seconds since epoch

        # Check if we should skip the cache check to avoid frequent checks
        # This is useful to avoid unnecessary cache checks during streaming
        # Check every 2 seconds
        if not force_cache_check and now - self._last_stop_check < 2:
            return
        self._last_stop_check = now

        if await cache.aget(self._stop_cache_key):
            logger.info("stream_stopped", conversation_id=self.conversation.id)
            await cache.adelete(self._stop_cache_key)
            raise StreamCancelException()
        return

    async def _clean(self):
        """
        Clean up the agent service.

        This method is called when the agent service is no longer needed.
        It can be used to release resources or perform any necessary cleanup.
        """
        self._last_stop_check = 0
        self._last_finish_reason = None
        self._docs_link_sources = []
        self._meter = TokenMeter(self.user.pk, self.conversation_agent.configuration)
        self._turn_started_at = time.monotonic()
        # A new run id scopes this turn's chunks, so a turn running at the same
        # time on the same conversation cannot fold, overwrite or delete them.
        self._trail = TurnTrail(self.conversation, log=self._turn_log)
        await cache.adelete(self._stop_cache_key)

    def _build_truncation_hooks(self) -> Hooks:
        """Record each model response's finish reason, so `_is_truncated` can read it."""
        _hooks = Hooks()

        @_hooks.on.after_model_request
        async def _detect_truncation(_ctx, *, request_context, response):  # pylint: disable=unused-argument
            self._last_finish_reason = response.finish_reason
            return response

        return _hooks

    def _build_image_cap_hooks(self) -> Hooks:
        """Keep each model request within the model's image limit.

        A hook rather than a history processor: `ProcessHistory` writes its
        result back into the run, which is what gets persisted, and the stored
        history must keep every image.
        """
        _hooks = Hooks()
        max_images = self.model_configuration.max_images_per_request

        @_hooks.on.before_model_request
        async def _cap_images(_ctx, request_context):
            request_context.messages = cap_images(request_context.messages, max_images)
            return request_context

        return _hooks

    @property
    def _is_truncated(self) -> bool:
        """True when the last model response stopped at the output token limit.

        The last round decides: in a tool loop, a round cut off at the limit whose
        tool call still parsed lets the run continue, and the answer the user reads
        is the final round's.
        """
        return self._last_finish_reason == LENGTH_FINISH_REASON

    # --------------------------------------------------------------------- #
    # Core agent runner
    # --------------------------------------------------------------------- #

    async def _prepare_agent_run(self, user_message: UIMessage) -> TurnInputs:
        """Prepare the turn's inputs, and hand the question to the Langfuse trace."""
        inputs = await prepare_turn_inputs(
            user_message,
            conversation=self.conversation,
            agent=self.conversation_agent,
            trail=self._trail,
            document_upload_enabled=self._is_document_upload_enabled,
        )
        if self._langfuse_available and self._langfuse_span is not None:
            self._langfuse_span.update(
                input=inputs.user_prompt if self._store_analytics else "REDACTED",
            )
        return inputs

    def _build_model_history(self, history: list[ModelMessage]) -> list[ModelMessage]:
        """Compact tool cycles and trim to the runtime window for this turn.

        Pure transformation of the message list sent to the model: no LLM, no
        DB writes. The summarized prefix is represented by the persisted summary
        (injected via dynamic instructions), not by these messages.
        """
        cleaned_history = safe_clean_tool_history(history)
        return build_active_history(
            cleaned_history,
            self._history_summary_checkpoint,
            settings.CONVERSATION_SUMMARY_CONTEXT_MESSAGES,
            self._conversation_message_token_budget,
        )

    async def _wait_for_history_summary(
        self,
        claim_deadline: float | None = None,
    ) -> AsyncGenerator[events_v4.DataPart, None]:
        """Wait for the summarization task while its claim is live.

        Yields keep-alive data parts so proxies don't kill the idle SSE
        stream. Returns when the summary lands (checkpoint advanced past
        ours), or once the claim has been dead *continuously* for
        ``HISTORY_SUMMARY_CLAIM_DEAD_GRACE_SECONDS`` and, when
        ``claim_deadline`` (monotonic clock) is given, that deadline has also
        passed without a worker claiming.

        The dead-claim grace exists because the task releases its claim in
        `finally` even when Celery is about to retry it: without the grace the
        turn would fail during a retry backoff that was about to succeed. A
        reappearing claim resets the grace, so each retry attempt is waited out
        afresh — bounded overall by the claim TTL per attempt.
        """
        claim_dead_since: float | None = None
        while True:
            await self.conversation.arefresh_from_db(
                fields=[
                    "history_summary",
                    "history_summary_checkpoint",
                    "history_summary_claimed_at",
                ]
            )
            if self.conversation.history_summary_checkpoint > self._history_summary_checkpoint:
                return
            now = time.monotonic()
            if self.conversation.history_summarization_claim_is_live:
                claim_dead_since = None
            else:
                if claim_dead_since is None:
                    claim_dead_since = now
                if now - claim_dead_since >= HISTORY_SUMMARY_CLAIM_DEAD_GRACE_SECONDS and (
                    claim_deadline is None or now >= claim_deadline
                ):
                    return
            yield events_v4.DataPart(data=[{"type": "keep_alive"}])
            await asyncio.sleep(HISTORY_SUMMARY_POLL_INTERVAL_SECONDS)

    async def _run_history_summary_phase(
        self, history: list[ModelMessage]
    ) -> AsyncGenerator[events_v4.Event | PreparedHistory, None]:
        """Run the conversation-summary phase, then trim the history.

        This runs before agent.iter so dynamic instructions can read the
        updated summary in the same model request. When the message budget is
        exceeded it emits a visible `summarize` tool call (running -> done) and
        blocks the turn while a Celery worker generates the summary: enqueue the
        task, wait on its claim, then adopt whatever landed. Generation is
        Celery-only — if no summary lands (worker down) and the turn is still
        over budget, it raises `SummarizationRequiredError` rather than answering
        with degraded context. Always trims the history and yields the result as
        the final item (the `DocumentParsingResult` sentinel pattern).
        """
        should_emit_summary_event = should_generate_conversation_summary(
            history,
            summary_checkpoint=self._history_summary_checkpoint,
            message_token_budget=self._conversation_message_token_budget,
            context_messages=settings.CONVERSATION_SUMMARY_CONTEXT_MESSAGES,
        )
        if should_emit_summary_event:
            tool_call_id = str(uuid.uuid4())
            summarization_started_at = time.monotonic()
            # Reported before the yield: the consumer may drop the stream there,
            # which would kill this generator and lose the start of the funnel.
            await acapture_event(
                "conversation_summarization_started",
                self.user.pk,
                properties={"conversation_id": str(self.conversation.pk)},
            )
            yield events_v4.ToolCallPart(
                tool_call_id=tool_call_id,
                tool_name="summarize",
                args={"state": "running", "summary_scope": "conversation"},
            )
            claim_deadline = None
            if not self.conversation.history_summarization_claim_is_live:
                # Nobody is generating: enqueue the task (the summarized prefix
                # predates this turn, so DB state is current), then give the
                # worker a grace window to pick it up and claim.
                await sync_to_async(summarize_conversation_history.delay)(str(self.conversation.pk))
                claim_deadline = time.monotonic() + SUMMARIZATION_ENQUEUE_CLAIM_GRACE_SECONDS
            async for keep_alive in self._wait_for_history_summary(claim_deadline=claim_deadline):
                yield keep_alive
            # Adopt whatever landed while we waited.
            self._history_summary = self.conversation.history_summary.strip() or None
            self._history_summary_checkpoint = max(self.conversation.history_summary_checkpoint, 0)
            if should_generate_conversation_summary(
                history,
                summary_checkpoint=self._history_summary_checkpoint,
                message_token_budget=self._conversation_message_token_budget,
                context_messages=settings.CONVERSATION_SUMMARY_CONTEXT_MESSAGES,
            ):
                # No summary landed and still over budget: no degraded turn.
                await acapture_event(
                    "conversation_summarization_failed",
                    self.user.pk,
                    properties={
                        "conversation_id": str(self.conversation.pk),
                        "waited_seconds": round(time.monotonic() - summarization_started_at, 3),
                    },
                )
                raise SummarizationRequiredError(
                    "Conversation summary did not land while the history exceeds the budget."
                )
            await acapture_event(
                "conversation_summarization_succeeded",
                self.user.pk,
                properties={
                    "conversation_id": str(self.conversation.pk),
                    "waited_seconds": round(time.monotonic() - summarization_started_at, 3),
                },
            )
            yield events_v4.ToolResultPart(
                tool_call_id=tool_call_id,
                result={"state": "done"},
            )

        yield PreparedHistory(history=self._build_model_history(history))

    def _setup_web_search(self, force_web_search: bool) -> bool:
        """Configure web search if forced. Returns whether web search is actually
        forced."""
        if not force_web_search:
            return False
        if not self._is_web_search_enabled:
            logger.warning("forced_web_search_disabled")
            return False

        if not self.conversation_agent.is_web_search_configured():
            logger.warning("forced_web_search_unavailable")
            return False

        self._context_deps.web_search_enabled = True

        @self.conversation_agent.instructions
        def force_web_search_prompt() -> str:
            """Dynamic system prompt function to force web search."""
            return "You must call the web_search tool before answering the user request."

        return True

    def _setup_connector_instruction(self, connector: UserConnector) -> None:
        """Tell the model a forced connector could not be reached.

        Only called on a forced turn whose connection failed: whenever the tools
        reach the run, their toolset carries the instruction itself. The wording
        is the connector's; wiring it onto the agent is ours.
        """

        @self.conversation_agent.instructions
        def connector_prompt() -> str:
            """Dynamic system prompt function for an unreachable forced connector."""
            return connector.instruction()

    async def _enter_connector_toolsets(
        self, stack: AsyncExitStack, force_connectors: Collection[str]
    ) -> tuple[list, dict[str, bool]]:
        """Record this turn's forces, then connect each connector's toolsets.

        The forces are recorded first because they stand in for the opt-in:
        they decide whether there are toolsets to connect at all.

        Each connector is entered on its own deadline, so one that is down or
        slow costs the turn only its own tools. Returns the connected toolsets,
        and whether each connector that had toolsets to enter got through, by slug.
        """
        self._connectors.force(force_connectors)

        toolsets = []
        connected: dict[str, bool] = {}
        for connector in self._connectors:
            wanted = connector.toolsets()
            if not wanted:
                continue
            entered = await enter_mcp_toolsets(
                stack,
                wanted,
                # None means no limit, as for asyncio.timeout.
                timeout=connector.init_timeout,
            )
            toolsets.extend(entered)
            connected[connector.connector_id] = bool(entered)
        return toolsets, connected

    async def _settle_forced_connectors(self, connected: dict[str, bool]):
        """Report each forced connector this turn, once they are all entered.

        A forced connector is reported whatever came of it. An unforced one
        needs nothing here: connected tools bring their own instruction, and a
        connector that failed silently stays silent.
        """
        # Leaves out a force the gates denied, which stays silent by design.
        for connector in self._connectors.forced():
            async for event in self._settle_forced_connector(
                connector, connected.get(connector.connector_id, False)
            ):
                yield event

    async def _settle_forced_connector(self, connector: UserConnector, connected: bool):
        """Settle one forced connector: instruct the model, and tell the user."""
        connector.mark_connected(connected)
        if not connected:
            self._setup_connector_instruction(connector)
        async for event in self._report_forced_connector(connector, connected):
            yield event

    async def _report_forced_connector(self, connector: UserConnector, connected: bool):
        """Record a forced connector, and tell the UI when it was missing.

        Button usage is the adoption signal the Settings opt-in cannot give:
        standing consent says a user is willing, forcing says they reached for
        it. `reachable` doubles as the outage rate behind the notice — it is
        whether we got through, not `available`, which is the standing state of
        the connector for this user.
        """
        await acapture_event(
            "connector_forced",
            self.user.pk,
            properties={"connector_id": connector.connector_id, "reachable": connected},
        )
        if connected:
            return

        yield connector_unavailable_notice(connector.connector_id)

    async def _check_should_enable_rag(self, conversation_has_own_documents: bool) -> bool:
        """Check if RAG should be enabled based on actually-indexed documents.

        The tool is registered when any of the following holds:
        - The current user message carries documents (in-message uploads).
        - The conversation has at least one attachment with a populated
          ``rag_document_id`` (i.e. ``parse_and_store_document`` succeeded
          end-to-end against the RAG backend).
        - The conversation belongs to a project that has at least one such
          attachment.

        ``rag_document_id`` is the strongest available "this attachment is
        actually searchable" signal: it is written only after a successful
        round-trip through the configured RAG backend (parse + store), which
        means a transient store-side failure that left the parsed markdown
        companion behind no longer trips the gate.

        The Find backend currently never returns a per-document id even on a
        successful index call, so Find-only deployments will see RAG disabled
        until per-document ids are wired in. This is documented as a known
        limitation alongside Find's other per-document gaps.
        """

        if not self._is_document_upload_enabled:
            return False

        if (
            conversation_has_own_documents
            and self.conversation.index_state == CollectionIndexState.INDEXED
        ):
            return True

        indexed_qs = models.ChatConversationAttachment.objects.filter(
            rag_document_id__isnull=False,
        ).exclude(rag_document_id="")

        has_documents = await indexed_qs.filter(conversation=self.conversation).aexists()
        if has_documents:
            return True

        if self.conversation.project_id:
            return await indexed_qs.filter(project_id=self.conversation.project_id).aexists()

        return False

    async def _fetch_document_data(
        self, document: "BinaryContent | DocumentUrl"
    ) -> tuple[str | None, bytes]:
        """Return (storage_key, raw_bytes). key is None for BinaryContent inlines."""
        if isinstance(document, DocumentUrl):
            if not document.url.startswith(DOCUMENT_URL_PREFIX):
                raise ValueError("External document URL are not accepted yet.")
            key = document.url[len(DOCUMENT_URL_PREFIX) :]

            def _read():
                """Read the document's raw bytes from object storage."""
                with default_storage.open(key, "rb") as file:
                    return file.read()

            return key, await asyncio.to_thread(_read)
        return None, document.data

    async def _parse_input_documents(self, documents: List[BinaryContent | DocumentUrl]):
        """
        Parse and store input documents in the conversation's document store.

        This is the core document processing method that:
        1. Validates all document URLs belong to this conversation (security)
        2. Creates a vector store collection if one doesn't exist
        3. For each document:
             - Enqueues the parse + RAG store on a Celery worker (reading the
               file from storage by key) and blocks on the result
             - Persists the backend document id on the attachment row
             - Records the markdown companion the task wrote for non-text
               files (PDF → MD) as an attachment row

        Security: Documents are validated to ensure their URLs match the pattern
         `/media-key/{conversation_pk}/...` to prevent cross-conversation access.

        The parse + store runs in the `index_conversation_document_task`
        Celery task rather than in-process, so the heavy, hostile-input-exposed
        work is off the request process and capped by the Celery task time limits.
        The turn blocks on the task result, so the UX is unchanged.

        Only stored documents (DocumentUrl) are supported; inline BinaryContent
        has no storage key for the worker to read and is rejected.

        Args:
            documents: List of DocumentUrl (storage reference). BinaryContent is rejected.

        Raises:
            ValueError: If document URL doesn't belong to this conversation
            ValueError: If external URLs are provided (not yet supported)
            ValueError: If a document is inline BinaryContent (unsupported)
        """

        # Early external document URL rejection
        if any(
            not document.url.startswith(DOCUMENT_URL_PREFIX)
            for document in documents
            if isinstance(document, DocumentUrl)
        ):
            raise ValueError("External document URL are not accepted yet.")
        if any(
            not document.url.startswith(f"{DOCUMENT_URL_PREFIX}{self.conversation.pk}/")
            for document in documents
            if isinstance(document, DocumentUrl)
        ):
            raise ValueError("Document URL does not belong to the conversation.")

        document_store = document_store_backend(self.conversation.collection_id)
        if not document_store.collection_id:
            # Create a new collection for the conversation
            collection_id = document_store.create_collection(
                name=f"conversation-{self.conversation.pk}",
            )
            self.conversation.collection_id = str(collection_id)
            await self.conversation.asave(update_fields=["collection_id", "updated_at"])

        any_indexed = False
        for document in documents:
            if not isinstance(document, DocumentUrl):
                # Inline document bytes (BinaryContent) are not produced by the
                # chat UI, which always uploads to storage first. Only a stored
                # document can be parsed off-process by the Celery task, which
                # reads the file from storage by key.
                raise ValueError("Inline document content is not supported for parsing.")

            # Extract the storage key; the guard above already asserted every
            # DocumentUrl belongs to this conversation.
            key = document.url[len(DOCUMENT_URL_PREFIX) :]

            # Offload parse + RAG store to a Celery worker so the heavy,
            # hostile-input-exposed work runs off the request process and under
            # the task time limits. The turn blocks on the result (UX unchanged):
            # a timeout or parse error propagates out and is surfaced by the
            # caller's error handling.
            # The publish is a synchronous Redis round trip, so run it in a
            # thread like the `.get()`/`.forget()` below to keep the event
            # loop free for other streams.
            async_result = await asyncio.to_thread(
                index_conversation_document_task.delay,
                self.conversation.collection_id,
                key,
                document.identifier,
                document.media_type,
                self.user.sub,
            )
            try:
                companion_key, rag_document_id = await asyncio.to_thread(
                    async_result.get,
                    timeout=settings.DOCUMENT_PARSE_RESULT_TIMEOUT_SECONDS,
                )
            except CeleryTimeoutError:
                # The task may still be waiting in the queue; revoke it so it
                # doesn't run (and store chunks) after the user has already seen
                # this turn fail. A task that is already executing is not stopped
                # by revoke; the Celery hard time limit caps it instead.
                await asyncio.to_thread(async_result.revoke)
                raise
            finally:
                # Drop the task result from the result backend once the task has
                # finished: it has been consumed on success, and is useless on
                # failure. If the task is still queued or running (timeout path
                # above), a result written later sits in Redis until
                # CELERY_RESULT_EXPIRES.
                await asyncio.to_thread(async_result.forget)

            # Persist the backend-side document id on the original attachment row.
            if rag_document_id:
                any_indexed = True
                await models.ChatConversationAttachment.objects.filter(
                    conversation_id=self.conversation.pk, key=key
                ).aupdate(rag_document_id=rag_document_id, is_indexed=True)

            if companion_key:
                # The task wrote the Markdown companion (non-text inputs only) to
                # a distinct key, so the original file stays intact; record it.
                await models.ChatConversationAttachment.objects.acreate(
                    conversation=self.conversation,
                    uploaded_by=self.user,
                    key=companion_key,
                    file_name=f"{document.identifier}.md",
                    content_type=MARKDOWN_MIME_TYPE,
                    conversion_from=key,
                    upload_state=models.AttachmentStatus.READY,
                )

        if any_indexed:
            self.conversation.index_state = CollectionIndexState.INDEXED
            await self.conversation.asave(update_fields=["index_state", "updated_at"])

    def _setup_docs_links_instruction(self, notes: List[str]) -> None:
        """Tell the model what happened to each pasted Docs link this turn."""
        if not notes:
            return

        @self.conversation_agent.instructions
        def docs_links_note() -> str:
            """Inject the outcome of reading each pasted Docs link."""
            return "\n".join(notes)

    async def _build_documents_listing(self) -> DocumentsListing | None:
        """Assemble the per-turn document listing (inlined vs tool-call-only)."""
        budget_ratio = settings.DOCUMENT_CONTEXT_BUDGET_RATIO
        security_buffer_tokens = settings.DOCUMENT_CONTEXT_SECURITY_BUFFER_TOKENS
        # Restrict to READY uploads on both arms: PENDING / ANALYZING /
        # SUSPICIOUS rows are not yet usable (still being malware-scanned, or
        # quarantined), and surfacing their UUID in the system-prompt listing
        # would let the model target attachments it cannot actually read.
        # Spreadsheets are queried through the tabular tools, never inlined.
        text_attachments = await sync_to_async(list)(
            self.conversation.attachments.filter(
                content_type__startswith=TEXT_MIME_PREFIX,
                upload_state=models.AttachmentStatus.READY,
            )
            .exclude(content_type__in=TABULAR_MIME_TYPES)
            .order_by("created_at", "id")
        )
        project_text_attachments: list = []
        if self.conversation.project_id:
            project_text_attachments = await sync_to_async(list)(
                models.ChatConversationAttachment.objects.filter(
                    project_id=self.conversation.project_id,
                    content_type__startswith=TEXT_MIME_PREFIX,
                    upload_state=models.AttachmentStatus.READY,
                ).order_by("created_at", "id")
            )
        max_token_context = self.model_configuration.max_token_context

        # Cache the DocumentsListing: building it requires reading every text
        # attachment from object storage and tokenizing it. The fingerprint includes
        # each attachment's updated_at (conversation + project) so any edit
        # invalidates the cache.
        fingerprint_parts = [
            f"conv={self.conversation.id}",
            f"user={getattr(self.user, 'id', None)}",
            f"model={self.model_hrid}",
            f"max_ctx={max_token_context}",
            f"ratio={budget_ratio}",
            f"buffer={security_buffer_tokens}",
            *(f"{att.id}:{att.updated_at.isoformat()}" for att in text_attachments),
            *(f"proj:{att.id}:{att.updated_at.isoformat()}" for att in project_text_attachments),
        ]
        cache_key = (
            "doc_ctx_instr:"
            + hashlib.sha256("|".join(fingerprint_parts).encode("utf-8")).hexdigest()
        )

        cached = await sync_to_async(cache.get)(cache_key)
        if cached is not None:
            return cached

        listing = await build_documents_listing(
            conversation_id=str(self.conversation.id),
            text_attachments=text_attachments,
            project_text_attachments=project_text_attachments,
            model_hrid=self.model_hrid,
            max_token_context=max_token_context,
            budget_ratio=budget_ratio,
            security_buffer_tokens=security_buffer_tokens,
        )
        await sync_to_async(cache.set)(cache_key, listing, CACHE_TIMEOUT)
        return listing

    async def _build_document_context_instruction(self) -> str:
        """Render the document listing into a system-prompt instruction string."""
        listing = await self._build_documents_listing()
        return render_listing(listing) if listing is not None else ""

    def _setup_rag_tools(self, document_context_instruction: str = "") -> None:
        """Register RAG-related tools and instructions on the conversation agent."""
        add_document_rag_search_tool(self.conversation_agent)

        @self.conversation_agent.instructions
        def summarization_system_prompt() -> str:
            """Inject the document-summarization system prompt."""
            return DOCUMENT_SUMMARIZE_SYSTEM_PROMPT

        # Inform the model (system-level) that documents are attached and available
        @self.conversation_agent.instructions
        def attached_documents_note() -> str:
            """Inform the model that user documents are attached and available."""
            base_note = (
                "[Internal context] User documents are attached to this conversation. "
                "Do not request re-upload of documents; consider them already available "
                "either here in context or via the internal store."
            )
            if not document_context_instruction:
                return base_note
            return f"{base_note}\n\n{document_context_instruction}"

        @self.conversation_agent.tool(
            name="summarize",
            retries=2,
            description=DOCUMENT_SUMMARIZE_TOOL_DESCRIPTION,
        )
        @functools.wraps(document_summarize)
        async def summarize(ctx: RunContext, *args, **kwargs) -> ToolReturn:
            """Wrap the document_summarize tool to provide context and add the tool."""
            return await document_summarize(ctx, *args, **kwargs)

        # `summarize_project` is only useful when the conversation belongs to a
        # project. Registering it unconditionally would clutter the toolset for
        # standalone conversations and let the LLM call a tool that always errors.
        if self.conversation.project_id:

            @self.conversation_agent.tool(
                name="summarize_project",
                retries=2,
                description=DOCUMENT_SUMMARIZE_PROJECT_TOOL_DESCRIPTION,
            )
            @functools.wraps(document_summarize_project)
            async def summarize_project(ctx: RunContext, *args, **kwargs) -> ToolReturn:
                """Wrap the document_summarize_project tool."""
                return await document_summarize_project(ctx, *args, **kwargs)

    async def _setup_tabular_tools(self) -> None:
        """Register the tabular tools when the conversation has READY spreadsheets."""
        if not self._is_document_upload_enabled:
            return
        file_names = [
            file_name
            async for file_name in models.ChatConversationAttachment.objects.filter(
                conversation=self.conversation,
                content_type__in=TABULAR_MIME_TYPES,
                upload_state=models.AttachmentStatus.READY,
            )
            .order_by("created_at", "id")
            .values_list("file_name", flat=True)
        ]
        if not file_names:
            return

        @self.conversation_agent.instructions
        def tabular_instruction() -> str:
            """Tell the model which spreadsheets are attached and how to query them."""
            return TABULAR_SYSTEM_PROMPT.format(files=json.dumps(file_names, ensure_ascii=False))

        self.conversation_agent.tool(
            name="describe_tables", retries=2, description=DESCRIBE_TABLES_TOOL_DESCRIPTION
        )(describe_tables)
        self.conversation_agent.tool(
            name="query_table", retries=3, description=QUERY_TABLE_TOOL_DESCRIPTION
        )(query_table)

    def _setup_web_search_tool(self) -> None:
        """Register model-specific web search tool when configured."""
        if self._web_search_tool_registered:
            return
        configuration = self.conversation_agent.configuration
        if not getattr(configuration, "web_search", None):
            return

        async def only_if_web_search_enabled(ctx, tool_def):
            """Prepare function to include a tool only if web search is enabled in the context."""
            return tool_def if ctx.deps.web_search_enabled else None

        web_search_impl = import_string(configuration.web_search)

        @self.conversation_agent.tool(
            name="web_search",
            retries=1,
            prepare=only_if_web_search_enabled,
            description=WEB_SEARCH_TOOL_DESCRIPTION,
        )
        @functools.wraps(web_search_impl)
        async def web_search(ctx: RunContext, *args, **kwargs) -> ToolReturn:
            """Wrap the web_search tool to provide context and add the tool."""
            return await web_search_impl(ctx, *args, **kwargs)

        self._web_search_tool_registered = True

    def _setup_presentation_tool(self) -> None:
        """Register the slide deck generation and update tools when the feature is enabled."""
        if self._presentation_tool_registered or not self._is_presentation_generation_enabled:
            return

        @self.conversation_agent.tool(
            name="generate_presentation",
            retries=1,
            description=GENERATE_PRESENTATION_TOOL_DESCRIPTION,
        )
        @functools.wraps(generate_presentation)
        async def generate_presentation_tool(ctx: RunContext, *args, **kwargs) -> ToolReturn:
            """Wrap the generate_presentation tool to provide context and add the tool."""
            return await generate_presentation(ctx, *args, **kwargs)

        @self.conversation_agent.tool(
            name="update_presentation",
            retries=1,
            description=UPDATE_PRESENTATION_TOOL_DESCRIPTION,
        )
        @functools.wraps(update_presentation)
        async def update_presentation_tool(ctx: RunContext, *args, **kwargs) -> ToolReturn:
            """Wrap the update_presentation tool to provide context and add the tool."""
            return await update_presentation(ctx, *args, **kwargs)

        self._presentation_tool_registered = True

    def _setup_calculator_tool(self) -> None:
        """Register the arithmetic tool so the model never computes in its head."""
        if self._calculator_tool_registered:
            return

        @self.conversation_agent.instructions
        def calculator_instruction() -> str:
            """Inject the calculator system prompt."""
            return CALCULATE_SYSTEM_PROMPT

        self.conversation_agent.tool(
            name="calculate", retries=2, description=CALCULATE_TOOL_DESCRIPTION
        )(calculate_expression)
        self._calculator_tool_registered = True

    def _setup_self_documentation_tool(self) -> None:
        """Register a tool exposing static and runtime self-documentation metadata."""
        if self._self_documentation_tool_registered:
            return

        @self.conversation_agent.instructions
        def self_documentation_instruction() -> str:
            """Inject the self-documentation system prompt."""
            return SELF_DOCUMENTATION_SYSTEM_PROMPT

        @self.conversation_agent.tool(
            name="self_documentation",
            retries=2,
            description=SELF_DOCUMENTATION_TOOL_DESCRIPTION,
        )
        async def self_documentation(_ctx: RunContext) -> ToolReturn:
            """Return a single payload with static and runtime assistant metadata."""
            return ToolReturn(
                return_value=await build_self_documentation_payload(
                    model_hrid=self.model_hrid,
                    model_configuration=self.conversation_agent.configuration,
                    tools_configuration={
                        "web_search_feature_enabled": self._is_web_search_enabled,
                        "smart_web_search_enabled": self._is_smart_search_enabled,
                        "document_upload_enabled": self._is_document_upload_enabled,
                        "web_search_runtime_enabled": _ctx.deps.web_search_enabled,
                    },
                ),
                metadata={"sources": [str(_("Internal Documentation of the AI Assistant"))]},
            )

        self._self_documentation_tool_registered = True

    async def _handle_input_documents(
        self,
        input_documents: List[BinaryContent | DocumentUrl],
        docs_document_ids: List[uuid.UUID],
        conversation_has_own_documents: bool,
    ) -> AsyncGenerator[events_v4.Event | DocumentParsingResult, None]:
        """
        Handle document parsing with streaming progress events.

        This method processes documents attached to the user's message and the
        Docs documents it links to:
        1. Emits a ToolCallPart event to show "document_parsing" in the UI
        2. Snapshots the linked Docs documents (failures become model notes)
        3. Calls _parse_input_documents() to store documents in the vector store
        4. Replaces the previous Docs snapshots once the new ones are indexed
        5. Emits ToolResultPart with success/error status
        6. Yields a DocumentParsingResult marker as the final item

        The DocumentParsingResult pattern allows the caller to:
        - Yield all events to the stream in real-time
        - Check the final result to decide whether to continue or abort

        If document upload is disabled but documents are provided, they are
        silently ignored with a warning log.

        Yields:
            events_v4.Event: Tool call/result events for UI feedback
            DocumentParsingResult: Final marker with success status (must be last)
        """
        if not self._is_document_upload_enabled and input_documents:
            logger.warning("input_documents_ignored_upload_disabled")
            input_documents = []

        if not input_documents and not docs_document_ids:
            yield DocumentParsingResult(success=True, has_documents=conversation_has_own_documents)
            return

        _tool_call_id = str(uuid.uuid4())
        yield events_v4.ToolCallPart(
            tool_call_id=_tool_call_id,
            tool_name="document_parsing",
            args={
                "documents": [{"identifier": doc.identifier} for doc in input_documents]
                + [
                    {"identifier": docs_document_url(document_id)}
                    for document_id in docs_document_ids
                ]
            },
        )

        snapshots = []
        if docs_document_ids:
            snapshots, docs_notes = await store_docs_snapshots(
                self.conversation, self.user, self._context_deps.session or {}, docs_document_ids
            )
            self._turn_log(
                "docs_links_read",
                read=len(snapshots),
                failed=len(docs_document_ids) - len(snapshots),
            )
            self._setup_docs_links_instruction(docs_notes)
            input_documents = [
                *input_documents,
                *(
                    DocumentUrl(
                        url=f"{DOCUMENT_URL_PREFIX}{snapshot.key}",
                        identifier=snapshot.file_name,
                        media_type=MARKDOWN_MIME_TYPE,
                    )
                    for snapshot in snapshots
                ),
            ]
        if not input_documents:
            # Every Docs link failed: the model explains why, the indicator says so too.
            # The turn goes on, unlike a parsing error.
            yield events_v4.ToolResultPart(
                tool_call_id=_tool_call_id,
                result={"state": "error", "kind": "docs_links_unreadable"},
            )
            yield DocumentParsingResult(success=True, has_documents=conversation_has_own_documents)
            return

        try:
            await self._parse_input_documents(input_documents)
        except Exception as exc:  # pylint: disable=broad-except #noqa: BLE001
            await discard_snapshots(self.conversation, snapshots)
            error_kind = resolve_rag_error_code(exc)
            # No exc_info: the exception text can echo document content.
            logger.error(
                "input_documents_parse_failed",
                error_kind=error_kind,
                error_type=type(exc).__name__,
            )
            yield (
                events_v4.ToolResultPart(
                    tool_call_id=_tool_call_id,
                    result={"state": "error", "kind": error_kind, "error": str(exc)},
                )
            )
            yield (
                events_v4.FinishMessagePart(
                    finish_reason=events_v4.FinishReason.ERROR,
                    # Nothing has reached the model yet.
                    usage=AgentUsage().to_event(),
                )
            )
            yield DocumentParsingResult(success=False, has_documents=conversation_has_own_documents)
            return
        await delete_replaced_snapshots(self.conversation, snapshots)
        for snapshot in snapshots:
            source = SourceUrlUIPart(
                type="source-url",
                sourceId=str(uuid.uuid4()),
                url=docs_document_url(snapshot.docs_document_id),
                title=snapshot.file_name.removesuffix(".md"),
            )
            self._docs_link_sources.append(source)
            yield events_v4.SourcePart(id=source.sourceId, url=source.url, title=source.title)
        yield events_v4.ToolResultPart(tool_call_id=_tool_call_id, result={"state": "done"})
        yield DocumentParsingResult(success=True, has_documents=True)

    async def _docs_source_titles(self) -> dict[str, str]:
        """Titles of the conversation's Docs snapshots, by Docs URL."""
        snapshots = self.conversation.attachments.filter(docs_document_id__isnull=False)
        return {
            docs_document_url(document_id): file_name.removesuffix(".md")
            async for document_id, file_name in snapshots.order_by("created_at").values_list(
                "docs_document_id", "file_name"
            )
        }

    def _update_langfuse_trace(self, run_output) -> None:
        """Update the Langfuse trace with the final output, if analytics are enabled."""
        if not self._langfuse_available or self._langfuse_span is None:
            return
        output = run_output if self._store_analytics else "REDACTED"
        self._langfuse_span.update(output=output)

    async def _finalize_conversation(  # pylint: disable=too-many-arguments,too-many-positional-arguments
        self,
        new_messages: list,
        run_output,
        usage: AgentUsage,
        ui_sources: List[SourceUrlUIPart],
        image_actions: ImagePostRunActions,
    ) -> AsyncGenerator[events_v4.Event, None]:
        """
        Finalize the conversation after the agent run completes.

        `usage` is this turn's alone.

        This method handles all post-processing:
        1. Final stop check (allows late cancellation)
        2. Saves the conversation with:
           - New messages (user request + assistant response)
           - UI sources (citations from tools)
           - Token usage statistics
           - Image URL mappings (signed → unsigned for storage)
        3. Auto-generates a title after N user messages (if not manually set)
        4. Persists the conversation to the database
        5. Emits title update event (if generated)
        6. Updates Langfuse trace with final output
        7. Emits FinishMessagePart to signal stream completion

        Yields:
            DataPart: Title update notification (if title was generated)
            FinishMessagePart: Always emitted last to signal completion
        """
        await self._agent_stop_streaming(force_cache_check=True)
        self._turn_log(
            "run_finished",
            prompt_tokens=usage.prompt_tokens,
            completion_tokens=usage.completion_tokens,
        )

        # Total tokens the model processed for this request, across every
        # tool-loop round-trip (RAG/web-search results fed back as input count
        # too): that is the real inference load the cooldown should reflect.
        request_tokens = usage.prompt_tokens + usage.completion_tokens

        conversation_usage = await sync_to_async(self._write_finished_turn)(
            final_output=new_messages,
            usage=usage,
            ui_sources=ui_sources,
            # Minted (and streamed) by _stream_content: the persisted message must
            # carry the same id the client already assigned to the live one.
            model_response_message_id=self._model_response_message_id,
            image_actions=image_actions,
        )

        self._turn_log("turn_stored")

        generated_title = await generate_title_if_needed(self.conversation, self.language)
        if generated_title:
            await sync_to_async(self.conversation.save)(update_fields=["title", "updated_at"])
            self._turn_log("conversation_named")

        await self._meter.charge(request_tokens)
        # Read the cooldown rather than take what that charge returned: the
        # turn charges as it goes, so by now there can be nothing left to
        # charge, and a charge of nothing reports no cooldown even when one is
        # in force. That is every turn of a model that does not stream. This is
        # the value `ChatCooldownThrottle` will enforce on the next request, so
        # it is the one the client has to count down.
        cooldown_seconds = await sync_to_async(get_cooldown_remaining)(self.user.pk)
        if cooldown_seconds:
            self._turn_log("cooldown_owed", seconds=cooldown_seconds)
            yield events_v4.DataPart(data=[{"type": "cooldown", "seconds": cooldown_seconds}])

        if generated_title:
            yield events_v4.DataPart(
                data=[
                    {
                        "type": "conversation_metadata",
                        "conversationId": str(self.conversation.pk),
                        "title": generated_title,
                    }
                ]
            )
        self._update_langfuse_trace(run_output)
        # Stream the CO2 annotation prepare_update_conversation persists, so the
        # live message carries it like a reload does. Only that key is stored:
        # the usage in the finish frame below is streamed but never persisted.
        if usage.co2_impact:
            yield events_v4.MessageAnnotationPart(annotations=[{"co2_impact": usage.co2_impact}])

        if self._is_truncated:
            yield events_v4.MessageAnnotationPart(annotations=[truncation_annotation()])

        # Vercel finish message. Its usage is the conversation's running total,
        # this turn included, not the turn's own.
        yield events_v4.FinishMessagePart(
            finish_reason=(
                events_v4.FinishReason.LENGTH if self._is_truncated else events_v4.FinishReason.STOP
            ),
            usage=conversation_usage.to_event(),
        )

    async def _reindex_phase(
        self, conversation_has_own_documents: bool
    ) -> AsyncGenerator[events_v4.Event, None]:
        """Bring the conversation's collection back up to date, if it is stale.

        Re-index (or report busy) when the conversation has READY attachments and
        its index is not current. INDEXING is included: reindex_conversation handles
        the concurrent-claim case by yielding a busy error when it cannot claim the row.

        The caller abandons the turn when one of these events is an error finish,
        which closes this generator before the refresh below - the same thing the
        inline version did by returning out of the loop.
        """
        is_conversation_deindexed = bool(
            self._is_document_upload_enabled
            and self.conversation.index_state
            in (
                CollectionIndexState.DEINDEXED,
                CollectionIndexState.ERROR,
                CollectionIndexState.INDEXING,
            )
            and conversation_has_own_documents
        )
        if not is_conversation_deindexed:
            return

        listing = await self._build_documents_listing()
        in_context_ids = (
            {doc.document_id for doc in listing.documents if doc.access == ACCESS_FULL_CONTEXT}
            if listing
            else set()
        )
        async for event in reindex_conversation(self.conversation, in_context_ids):
            yield event
        await self.conversation.arefresh_from_db(fields=["collection_id", "index_state"])

    @staticmethod
    async def _stream_phase(phase, sentinel_type, into: list) -> AsyncGenerator:
        """Stream a phase's events, keeping the result it ends on off the stream.

        A phase hands its result back as the last item of its own stream, because
        an async generator cannot return a value (the `DocumentParsingResult`
        sentinel pattern, documented on `_handle_input_documents`). This is that
        convention in one place: events go out, the sentinel lands in `into`.
        """
        async for item in phase:
            if isinstance(item, sentinel_type):
                into.append(item)
            else:
                yield item

    async def _prepare_tools(
        self, force_web_search: bool, conversation_has_own_documents: bool
    ) -> None:
        """Register the tools this turn is allowed to use."""
        self._setup_self_documentation_tool()
        self._setup_calculator_tool()
        self._setup_presentation_tool()
        self._setup_web_search_tool()
        self._setup_web_search(force_web_search)

        if await self._check_should_enable_rag(conversation_has_own_documents):
            document_context_instruction = await self._build_document_context_instruction()
            self._setup_rag_tools(document_context_instruction=document_context_instruction)

        await self._setup_tabular_tools()

    async def _run_agent(
        self,
        user_message: UIMessage,
        force_web_search: bool = False,
        force_connectors: Collection[str] = (),
    ) -> AsyncGenerator[events_v4.Event | events_v5.Event, None]:
        """Run the Pydantic AI agent and stream events.

        A pipeline: settle what the model needs to see, then hand over to
        `_stream_agent_run`. Each step that can end the turn on its own does so
        by way of the phase it belongs to.
        """
        if user_message.role != "user":
            return

        # A previous turn may have been cut short and left chunks behind. Fold
        # them before this turn reads the history, so the model sees the
        # interrupted exchange rather than a question with no answer.
        if await sync_to_async(persist_leftover_chunks)(self.conversation):
            self._turn_log("previous_turn_folded")

        inputs = await self._prepare_agent_run(user_message)
        # Both change as the phases below settle them.
        history = inputs.history
        conversation_has_own_documents = inputs.conversation_has_own_documents

        self._turn_log(
            "turn_prepared",
            history_messages=len(history),
            images=len(inputs.input_images),
            documents=len(inputs.input_documents),
        )

        # Held for the snapshots, which rewrite presigned image URLs to their
        # durable form before storing them.
        self._trail.image_actions = inputs.image_actions
        await self._trail.append_question(inputs.user_prompt, inputs.input_images)
        self._turn_log("question_stored")

        for pre_event in inputs.pre_stream_events:
            yield events_v4.DataPart(data=[pre_event])

        async for event in self._reindex_phase(conversation_has_own_documents):
            yield event
            if _is_error_finish(event):
                return

        docs_document_ids = []
        if self._is_docs_link_fetching_enabled:
            docs_document_ids, over_limit_notes = limit_docs_links(
                extract_docs_document_ids(inputs.user_prompt)
            )
            self._setup_docs_links_instruction(over_limit_notes)
        parsed: list[DocumentParsingResult] = []
        async for event in self._stream_phase(
            self._handle_input_documents(
                inputs.input_documents, docs_document_ids, conversation_has_own_documents
            ),
            DocumentParsingResult,
            parsed,
        ):
            yield event

        if not parsed or not parsed[-1].success:
            return

        conversation_has_own_documents = parsed[-1].has_documents

        # The budget check runs on `history` (stored previous turns) only; the incoming
        # user message is not counted, by design — a turn tipped over by it alone is caught
        # next turn, and the security buffer absorbs the overflow meanwhile (see ADR 0002).
        prepared: list[PreparedHistory] = []
        async for event in self._stream_phase(
            self._run_history_summary_phase(history), PreparedHistory, prepared
        ):
            yield event

        if prepared:
            history = prepared[-1].history

        await self._agent_stop_streaming(force_cache_check=True)
        await self._prepare_tools(force_web_search, conversation_has_own_documents)

        async for event in self._stream_agent_run(
            [inputs.user_prompt] + inputs.input_images,
            history,
            force_connectors,
            inputs.image_actions,
        ):
            yield event

    async def _stream_agent_run(
        self,
        agent_input: list,
        history: list[ModelMessage],
        force_connectors: Collection[str],
        image_actions: ImagePostRunActions,
    ) -> AsyncGenerator[events_v4.Event | events_v5.Event, None]:
        """Iterate the agent graph and store the turn it produced.

        Everything the model needs is settled by the time this runs: it enters the
        connector toolsets, streams the graph's events, and hands the finished run
        to `_finalize_conversation`.
        """
        async with AsyncExitStack() as stack:
            mcp_toolsets, connected = await self._enter_connector_toolsets(stack, force_connectors)

            async for event in self._settle_forced_connectors(connected):
                yield event

            append_filler_after_dangling_request(history)
            message_history = history if history else None
            _max_tokens = get_max_output_tokens(self.conversation_agent.configuration)
            model_settings = ModelSettings(max_tokens=_max_tokens) if _max_tokens else None

            async def snapshot_closed_tool_step(_ctx, request_context):
                """Snapshot the tool cycle once its returns are in the run.

                Pydantic AI adds them just before this hook, not when the
                model request node is handed out, which would be too early.
                """
                await self._trail.snapshot_closed_tool_step(run)
                return request_context

            self._turn_log("model_called")
            async with self.conversation_agent.iter(
                agent_input,
                # History passes through the ProcessHistory capability set on the agent.
                message_history=message_history,
                deps=self._context_deps,
                toolsets=mcp_toolsets,
                capabilities=[
                    Hooks(
                        before_model_request=snapshot_closed_tool_step,
                        tool_validate_error=soft_fail_last_invalid_tool_call,
                    )
                ],
                model_settings=model_settings,
            ) as run:
                mapper = TurnEventMapper(
                    trail=self._trail,
                    meter=self._meter,
                    check_stop=self._agent_stop_streaming,
                    model_configuration=self.conversation_agent.configuration,
                    supports_streaming=self._support_streaming,
                    fake_streaming_delay=self._fake_streaming_delay,
                    connectors=self._connectors,
                    seen_source_urls={source.url for source in self._docs_link_sources},
                    source_titles=await self._docs_source_titles(),
                )
                try:
                    async for event in mapper.events(run):
                        yield event
                except UnexpectedModelBehavior:
                    # Pydantic AI raises when the token limit cuts a response before
                    # any text or mid-tool-call. Store what was written and show the
                    # truncation notice rather than an error.
                    if not self._is_truncated:
                        raise
                    self._turn_log("token_limit_reached")
                    new_messages = _keep_truncated_text(run.new_messages())
                    run_output = None
                else:
                    # Extract values from run before exiting the context manager
                    new_messages = run.result.new_messages()
                    run_output = run.result.output
                usage = AgentUsage.from_run(run.usage)

        async for event in self._finalize_conversation(
            new_messages,
            run_output,
            usage,
            self._docs_link_sources + mapper.state.ui_sources,
            image_actions,
        ):
            yield event

    def _write_finished_turn(self, **kwargs) -> AgentUsage:
        """Store the turn and drop the chunks it was written from.

        One transaction, so the conversation never holds the turn twice: the
        chunks are only ever the copy of record while the turn has not landed.
        The turn is stored before the title is generated, which is an LLM
        round-trip during which a reload would otherwise show the answer
        missing.

        Returns the conversation's usage total, this turn included.
        """
        with transaction.atomic():
            # Re-read under a lock: a turn running in another tab may have
            # landed since this one loaded the conversation, and appending to
            # the stale copy would erase it.
            self.conversation.refresh_from_db(
                from_queryset=models.ChatConversation.objects.select_for_update(),
                fields=["messages", "pydantic_messages", "agent_usage"],
            )
            conversation_usage = prepare_update_conversation(
                self.conversation,
                is_truncated=self._is_truncated,
                question_stored=self._trail.question_stored,
                **kwargs,
            )
            self.conversation.save(
                update_fields=["messages", "pydantic_messages", "agent_usage", "updated_at"]
            )
            self._trail.drop_rows()
        return conversation_usage
