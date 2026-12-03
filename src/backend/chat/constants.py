"""Shared constants for the chat application."""

# MIME prefix used to identify attachments whose content can be fed to the LLM
# as raw text (markdown, plain, csv, ...). Excludes images and PDFs, which
# the LLM consumes through different channels.
TEXT_MIME_PREFIX = "text/"

# MIME prefix for image attachments - excluded from RAG indexing and routed
# through the LLM's vision channel instead.
IMAGE_MIME_PREFIX = "image/"

# Full MIME types used to label or route specific payloads.
PDF_MIME_TYPE = "application/pdf"  # routed to the dedicated PDF parser
MARKDOWN_MIME_TYPE = "text/markdown"  # markdown companion stored for indexed files
SSE_MIME_TYPE = "text/event-stream"  # Server-Sent Events streaming responses

# Spreadsheet attachments analyzed through the tabular tools (chat.tabular) instead of
# being RAG-indexed or inlined in the document context.
CSV_MIME_TYPES = ("text/csv", "application/csv")
XLSX_MIME_TYPE = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
TABULAR_MIME_TYPES = (*CSV_MIME_TYPES, XLSX_MIME_TYPE)

# Access values exposed to the model in the documents listing. Keep in sync
# with the `Access` Literal in chat.document_context_builder (Python's Literal
# can't reference module-level constants).
ACCESS_FULL_CONTEXT = "full-context"
ACCESS_TOOL_CALL_ONLY = "tool_call_only"

# Conversation summarization task limits. The claim TTL is the hard time
# limit plus a margin: past it, the claiming worker is provably dead
# (SIGKILLed at time_limit, OOM-killed, or crashed) and the claim stops
# blocking. Keep the three values consistent — the liveness math depends
# on TTL > TIME_LIMIT.
SUMMARIZATION_TASK_SOFT_TIME_LIMIT = 110  # seconds, raises SoftTimeLimitExceeded
SUMMARIZATION_TASK_TIME_LIMIT = 120  # seconds, worker is SIGKILLed
HISTORY_SUMMARY_CLAIM_TTL_SECONDS = SUMMARIZATION_TASK_TIME_LIMIT + 60

# Conversation re-index task limits. A run does one storage read and one RAG
# call per attachment. Past the TTL another turn may take the claim over. The
# TTL starts at the claim and the hard limit at the task start: a task queued
# over 60 s can still run then (known gap, see `_claim`). The waiting turn
# gives up a bit after the hard limit, as the tabular tools do.
# At the soft limit the task stops: the documents left count as failed and are
# retried by the next turn.
REINDEX_TASK_SOFT_TIME_LIMIT = 480  # seconds, raises SoftTimeLimitExceeded
REINDEX_TASK_TIME_LIMIT = 540  # seconds, worker is SIGKILLed
REINDEX_RESULT_TIMEOUT_SECONDS = REINDEX_TASK_TIME_LIMIT + 10
REINDEX_CLAIM_TTL_SECONDS = REINDEX_TASK_TIME_LIMIT + 60

# De-index task time limits. A run can process DEINDEX_MAX_PER_RUN conversations
# over HTTP, and the global 180/300 s limits would SIGKILL it mid-run and leave
# orphan collections. Keep the hard limit below the Redis visibility_timeout of 3600 s.
DEINDEX_TASK_SOFT_TIME_LIMIT = 1500  # seconds, raises SoftTimeLimitExceeded
DEINDEX_TASK_TIME_LIMIT = 1800  # seconds, worker is SIGKILLed

# Tabular query limits. The task limits bound the whole load + query; the caller
# stops waiting a bit after the hard limit.
TABULAR_QUERY_MAX_ROWS = 100
# Bounds every task output (description, query result, error), which goes into the
# model context: ~10k tokens.
TABULAR_MAX_OUTPUT_CHARS = 30_000
TABULAR_TASK_SOFT_TIME_LIMIT = 50  # seconds, raises SoftTimeLimitExceeded
TABULAR_TASK_TIME_LIMIT = 60  # seconds, worker is SIGKILLed
TABULAR_RESULT_TIMEOUT_SECONDS = TABULAR_TASK_TIME_LIMIT + 10
# The task stores its output under this prefix; the tool deletes it once read. It
# stops this long before the tool's deadline, to cover clock skew between pods.
TABULAR_RESULTS_PREFIX = "tabular-results/"
TABULAR_RESULT_WRITE_MARGIN_SECONDS = 5
# An output still stored this long after it was written will never be read: the
# periodic purge deletes it.
TABULAR_RESULTS_MAX_AGE_SECONDS = 3600

# After the triggering turn enqueues the summarization task, how long the
# wait loop tolerates "no live claim yet" before giving up and failing the
# turn (covers broker latency and a short worker backlog). Generation stays
# Celery-only; there is no inline fallback (see ADR 0002).
SUMMARIZATION_ENQUEUE_CLAIM_GRACE_SECONDS = 10

# The task releases its claim in `finally`, including when Celery is about to
# schedule a retry, so an absent claim does not mean generation is over. The
# waiting turn only gives up once the claim has been dead *continuously* for
# this long. It must exceed the longest single retry backoff (1s/2s/4s) plus
# broker latency; under a worker backlog the gap can still outlast it, in
# which case the turn fails while the retry goes on to persist the summary
# for the next turn.
HISTORY_SUMMARY_CLAIM_DEAD_GRACE_SECONDS = 10

# How often the waiting turn re-reads the conversation from the DB while a
# worker generates the summary. Each tick is an `arefresh_from_db`, so this
# bounds the DB load per concurrent over-budget turn; summaries take seconds,
# so a couple-second cadence is responsive enough.
HISTORY_SUMMARY_POLL_INTERVAL_SECONDS = 2

# How the turn in flight is written to `ChatStreamChunk`. Text is appended
# often and cheaply, and carries only what is new. A snapshot of the whole turn
# is appended only when its structure changes - the question, and a tool step
# once its returns are in the run - because it is the only kind of row that can
# carry structure and the request the answer belongs to. Rebuilding the turn
# means taking the last snapshot and adding the text appended after it, so
# these two numbers bound how much of an answer a turn cut short can lose.
STREAM_TEXT_FLUSH_INTERVAL_SECONDS = 0.25
STREAM_TEXT_FLUSH_CHARS = 200

# How long after its last row a turn is still considered to be running. Past
# it, the chunks are read as what an interrupted turn left behind rather than
# as an answer still on its way.
#
# Must stay comfortably above KEEPALIVE_INTERVAL: a turn blocked on a document
# parse or a tool call produces nothing for minutes, and what keeps it from
# reading as abandoned is the beat row the keepalive loop appends on every
# tick. Below that interval a running turn would look dead, and a turn from
# another tab would fold and delete its trail from under it. Above it, the only
# cost is that a turn whose reader vanished keeps looking live for one window,
# which resolves itself.
STREAM_LIVE_WINDOW_SECONDS = 120

# Presentation task limits (outline of a user template, build of a deck). The tools
# wait a bit past the hard limit, time spent in the queue included.
PRESENTATION_TASK_SOFT_TIME_LIMIT = 110  # seconds, raises SoftTimeLimitExceeded
PRESENTATION_TASK_TIME_LIMIT = 120  # seconds, worker is SIGKILLed
PRESENTATION_RESULT_TIMEOUT_SECONDS = PRESENTATION_TASK_TIME_LIMIT + 10
# The tasks write nothing this long before the tool's deadline, to cover clock skew.
PRESENTATION_WRITE_MARGIN_SECONDS = 5
# Content passed between the tools and the tasks; the tools delete it once used.
PRESENTATION_EXCHANGE_PREFIX = "presentation-exchange/"
