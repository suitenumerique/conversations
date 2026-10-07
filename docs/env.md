# Conversations variables

Here we describe all environment variables that can be set for the conversations application.

## conversations-backend container

These are the environment variables you can set for the `conversations-backend` container.

| Option                                          | Description                                                                                                                       | default                                                 |
|-------------------------------------------------|-----------------------------------------------------------------------------------------------------------------------------------|---------------------------------------------------------|
| DJANGO_ALLOWED_HOSTS                            | allowed hosts                                                                                                                     | []                                                      |
| DJANGO_SECRET_KEY                               | secret key                                                                                                                        |                                                         |
| DB_ENGINE                                       | engine to use for database connections                                                                                            | django.db.backends.postgresql_psycopg2                  |
| DB_NAME                                         | name of the database                                                                                                              | conversations                                           |
| DB_USER                                         | user to authenticate with                                                                                                         | dinum                                                   |
| DB_PASSWORD                                     | password to authenticate with                                                                                                     | pass                                                    |
| DB_HOST                                         | host of the database                                                                                                              | localhost                                               |
| DB_PORT                                         | port of the database                                                                                                              | 5432                                                    |
| MEDIA_BASE_URL                                  |                                                                                                                                   |                                                         |
| STORAGES_STATICFILES_BACKEND                    |                                                                                                                                   | servestatic.storage.CompressedManifestStaticFilesStorage |
| AWS_S3_ENDPOINT_URL                             | S3 endpoint                                                                                                                       |                                                         |
| AWS_S3_ACCESS_KEY_ID                            | access id for s3 endpoint                                                                                                         |                                                         |
| AWS_S3_SECRET_ACCESS_KEY                        | access key for s3 endpoint                                                                                                        |                                                         |
| AWS_S3_REGION_NAME                              | region name for s3 endpoint                                                                                                       |                                                         |
| AWS_STORAGE_BUCKET_NAME                         | bucket name for s3 endpoint                                                                                                       | conversations-media-storage                             |
| AWS_S3_DOMAIN_REPLACE                           | S3 domain used in every presigned URL (uploads, downloads, files sent to the model), when `AWS_S3_ENDPOINT_URL` is only reachable from the backend. In local Docker: `AWS_S3_ENDPOINT_URL=http://objectstorage:9000`, `AWS_S3_DOMAIN_REPLACE=http://localhost:9000` |                                                         |
| FILE_UPLOAD_MODE                                | how the frontend uploads files: `presigned_url` (straight to S3) or `backend_to_s3` (through the backend). See [File upload modes](file-upload-modes.md) | presigned_url                                           |
| FILE_TO_LLM_MODE                                | how the backend gives files to the model: `presigned_url`, `backend_base64` or `backend_temporary_url`. A remote model (e.g. Albert) cannot reach a local object storage: use `backend_base64`. See [File upload modes](file-upload-modes.md) | presigned_url                                           |
| ALBERT_API_KEY                                  | Albert API key, used by the default document parser and RAG backend (required by `FEATURE_FLAG_DOCUMENT_UPLOAD`)                  |                                                         |
| ALBERT_API_URL                                  | Albert API URL                                                                                                                    | https://albert.api.etalab.gouv.fr                       |
| ATTACHMENT_MAX_SIZE                             | maximum size of document in bytes                                                                                                 | 10485760                                                |
| CHAT_REQUEST_MAX_BODY_SIZE                      | maximum size in bytes of a chat request body (the messages sent by the frontend); larger ones get a 413                           | 2621440                                                 |
| VOICE_PROMPT_TRANSCRIPTION_HRID                 | `LLM_CONFIGURATIONS` entry of the speech-recognition model that transcribes voice prompts (OpenAI-compatible `/audio/transcriptions`, e.g. Albert `openweight-audio`); the entry must set a `provider` or `provider_name`. Unset disables voice prompts. | None |
| VOICE_PROMPT_TRANSCRIPTION_TIMEOUT              | Timeout in seconds of a voice prompt transcription request | 60 |
| VOICE_PROMPT_MAX_DURATION                       | Maximum duration of a voice prompt in seconds. Only the browser recorder enforces it, by stopping automatically; the backend checks the size (`VOICE_PROMPT_MAX_SIZE`) | 300 |
| VOICE_PROMPT_MAX_SIZE                           | Maximum size of a voice prompt recording in bytes. Recordings are uploaded through the application ingress: its body size limit must allow this size (with nginx-ingress, set `nginx.ingress.kubernetes.io/proxy-body-size`, whose default is 1m) | 10485760 |
| ATTACHMENT_PARSE_MAX_UNCOMPRESSED_SIZE          | max declared uncompressed size (bytes) for a ZIP-container document (DOCX/XLSX/PPTX/ODT); rejects decompression bombs before parse | 209715200                                               |
| ATTACHMENT_PARSE_MAX_COMPRESSION_RATIO          | max uncompressed/compressed ratio for a ZIP-container document; rejects suspiciously compressible decompression bombs             | 100                                                     |
| ATTACHMENT_PARSE_MAX_PDF_PAGES                  | max page count for an in-process PDF parse (AdaptivePdfParser, OpenAICompatibleOcrParser); caps the per-page extract loop         | 2000                                                    |
| TABULAR_JOIN_MAX_CELLS                          | largest join (rows x columns) the spreadsheet analysis may build; larger ones are refused to protect Celery worker memory          | 2000000                                                 |
| PROJECT_FILES_MAX_COUNT                         | max non-image attachments per project (companion markdown rows excluded). Bounds per-turn system-prompt token cost.               | 10                                                      |
| PROJECT_IMAGES_MAX_COUNT                        | max image attachments per project. Every image is pinned to every conversation turn; bounds vision-token cost and provider caps.   | 3                                                       |
| LANGUAGE_CODE                                   | default language                                                                                                                  | en-us                                                   |
| SPECTACULAR_SETTINGS_ENABLE_DJANGO_DEPLOY_CHECK |                                                                                                                                   | false                                                   |
| DJANGO_EMAIL_BACKEND                            | email backend library                                                                                                             | django.core.mail.backends.smtp.EmailBackend             |
| DJANGO_EMAIL_BRAND_NAME                         | alternative text of the La Suite logo in emails, shown with DJANGO_EMAIL_GOVERNMENT_BRANDING only. The name of the instance in emails is DJANGO_EMAIL_APP_NAME |                                                         |
| DJANGO_EMAIL_HOST                               | host name of email                                                                                                                |                                                         |
| DJANGO_EMAIL_HOST_USER                          | user to authenticate with on the email host                                                                                       |                                                         |
| DJANGO_EMAIL_HOST_PASSWORD                      | password to authenticate with on the email host                                                                                   |                                                         |
| DJANGO_EMAIL_LOGO_IMG                           | absolute url of the logo at the top of the project sharing emails                                                                 |                                                         |
| DJANGO_EMAIL_PORT                               | port used to connect to email host                                                                                                |                                                         |
| DJANGO_EMAIL_USE_TLS                            | use tls for email host connection                                                                                                 | false                                                   |
| DJANGO_EMAIL_USE_SSL                            | use sstl for email host connection                                                                                                | false                                                   |
| DJANGO_EMAIL_FROM                               | email address used as sender                                                                                                      | from@example.com                                        |
| DJANGO_EMAIL_URL_APP                            | public url of the frontend, with its scheme (e.g. https://assistant.example.com): base of the links in emails                     | required unless FEATURE_FLAG_PROJECT_SHARING is DISABLED |
| DJANGO_EMAIL_APP_NAME                           | name of the instance in emails: texts, signature and logo alt text                                                                 | L'Assistant                                             |
| DJANGO_EMAIL_GOVERNMENT_BRANDING                | show the Marianne font and the government and La Suite logos in emails (French government instances only)                         | false                                                   |
| DJANGO_CORS_ALLOW_ALL_ORIGINS                   | allow all CORS origins                                                                                                            | false                                                   |
| DJANGO_CORS_ALLOWED_ORIGINS                     | list of origins allowed for CORS                                                                                                  | []                                                      |
| DJANGO_CORS_ALLOWED_ORIGIN_REGEXES              | list of origins allowed for CORS using regulair expressions                                                                       | []                                                      |
| SENTRY_DSN                                      | sentry host                                                                                                                       |                                                         |
| SENTRY_TRACES_SAMPLE_RATE                       | sample rate (0 to 1) of backend performance traces, web and Celery; unset disables tracing. Enable Sentry's "Filter out health check transactions" inbound filter so k8s probes are not traced |                                                         |
| FRONTEND_CSS_URL                                | To add a external css file to the app                                                                                             |                                                         |
| FRONTEND_CONTACT_EMAIL                          | Email address shown in the help menu "Contact us" item (used to build a mailto link)                                              |                                                         |
| FRONTEND_DOCUMENTATION_URL                      | Documentation URL opened from the help menu "Documentation" item                                                                  |                                                         |
| FRONTEND_HOMEPAGE_FEATURE_ENABLED               | frontend feature flag to display the homepage                                                                                     | false                                                   |
| FRONTEND_SILENT_LOGIN_ENABLED                   | frontend fsilent login enabled                                                                                                    | false                                                   |
| FRONTEND_THEME                                  | frontend theme to use                                                                                                             |                                                         |
| POSTHOG_KEY                                     | posthog key for analytics                                                                                                         |                                                         |
| PROMETHEUS_METRICS_ENABLED                      | enable the Prometheus metrics on /metrics, see [metrics](metrics.md)                                                              | false                                                   |
| PROMETHEUS_API_KEY                              | bearer token required on /metrics (or PROMETHEUS_API_KEY_FILE); mandatory when metrics are enabled                                |                                                         |
| PROMETHEUS_METRICS_SSL_REDIRECT_EXEMPT          | exempt /metrics from the redirect to https, for an in-cluster scraper                                                             | false                                                   |
| PROMETHEUS_DB_METRICS_ENABLED                   | also count and time the SQL queries when metrics are enabled                                                                      | true                                                    |
| PROMETHEUS_CELERY_QUEUE_METRICS_ENABLED         | report the Celery queue length on /metrics, read from the broker at each scrape                                                   | true                                                    |
| PROMETHEUS_MULTIPROC_DIR                        | directory shared by the uvicorn workers to aggregate the metrics                                                                  | <tmp>/conversations-prometheus-<uid>                    |
| CELERY_BROKER_URL                               | celery broker url                                                                                                                 | redis://redis:6379/0                                    |
| CELERY_RESULT_BACKEND                           | celery result backend url (stores results for tasks the request awaits, e.g. conversation document parsing)                       | redis://redis:6379/0                                    |
| CELERY_RESULT_EXPIRES                           | how long unconsumed task results stay in redis, in seconds                                                                        | 3600                                                    |
| CELERY_REDIS_SOCKET_CONNECT_TIMEOUT             | seconds to wait for a connection to the celery broker and result backend redis (must be > 0)                                      | 5                                                       |
| CELERY_REDIS_SOCKET_TIMEOUT                     | seconds to wait for a celery broker or result backend redis reply before failing (must be > 0)                                    | 5                                                       |
| CELERY_BROKER_TRANSPORT_OPTIONS                 | celery broker transport options, merged over the socket timeouts above                                                            | {}                                                      |
| CELERY_TASK_ROUTES                              | maps task names to queues so heavy and fast tasks can run on separate workers ({} = default queue)                                | {}                                                      |
| CELERY_TASK_SOFT_TIME_LIMIT                     | celery soft per-task time limit in seconds (raises SoftTimeLimitExceeded; recorded as a failed parse)                             | 180                                                     |
| CELERY_TASK_TIME_LIMIT                          | celery hard per-task time limit in seconds (SIGKILLs the worker child)                                                            | 300                                                     |
| DOCUMENT_PARSE_RESULT_TIMEOUT_SECONDS           | max seconds a chat turn waits for the conversation document-parse task result before failing the turn                             | 360                                                     |
| MODEL_HEALTH_POLL_PROVIDER                      | provider polled by celery beat for model health ("" = off; only "albert" exists)                                                  |                                                         |
| MODEL_HEALTH_POLL_INTERVAL_SECONDS              | seconds between two model-health polls enqueued by beat, min 1 (the command lock still enforces poll_interval_minutes)            | 60                                                      |
| DEINDEX_INACTIVE_COLLECTIONS_CRON               | five-field cron string for the de-index of inactive RAG collections, evaluated in UTC; both day fields must match when both are restricted ("" = off) |                                                         |
| TABULAR_RESULTS_PURGE_CRON                      | five-field cron string (UTC) for deleting spreadsheet analysis outputs and presentation exchange files left for an hour ("" = off) | `23 * * * *`                                            |
| PROJECT_INVITATIONS_PURGE_CRON                  | five-field cron string (UTC) for deleting the project invitations expired for `PROJECT_INVITATION_RETENTION_DAYS` ("" = off) | `41 3 * * *` |
| SESSION_COOKIE_AGE                              | duration of the cookie session                                                                                                    | 60*60*12                                                |
| OIDC_CREATE_USER                                | create user on OIDC                                                                                                               | true                                                    |
| OIDC_RP_SIGN_ALGO                               | verification algorithm used OIDC tokens                                                                                           | RS256                                                   |
| OIDC_RP_CLIENT_ID                               | client id used for OIDC                                                                                                           | conversations                                           |
| OIDC_RP_CLIENT_SECRET                           | client secret used for OIDC                                                                                                       |                                                         |
| OIDC_OP_JWKS_ENDPOINT                           | JWKS endpoint for OIDC                                                                                                            |                                                         |
| OIDC_OP_AUTHORIZATION_ENDPOINT                  | Authorization endpoint for OIDC                                                                                                   |                                                         |
| OIDC_OP_TOKEN_ENDPOINT                          | Token endpoint for OIDC                                                                                                           |                                                         |
| OIDC_OP_USER_ENDPOINT                           | User endpoint for OIDC                                                                                                            |                                                         |
| OIDC_OP_LOGOUT_ENDPOINT                         | Logout endpoint for OIDC                                                                                                          |                                                         |
| OIDC_AUTH_REQUEST_EXTRA_PARAMS                  | OIDC extra auth parameters                                                                                                        | {}                                                      |
| OIDC_RP_SCOPES                                  | scopes requested for OIDC                                                                                                         | openid email                                            |
| LOGIN_REDIRECT_URL                              | login redirect url                                                                                                                |                                                         |
| LOGIN_REDIRECT_URL_FAILURE                      | login redirect url on failure                                                                                                     |                                                         |
| LOGOUT_REDIRECT_URL                             | logout redirect url                                                                                                               |                                                         |
| OIDC_USE_NONCE                                  | use nonce for OIDC                                                                                                                | true                                                    |
| OIDC_REDIRECT_REQUIRE_HTTPS                     | Require https for OIDC redirect url                                                                                               | false (true in Production)                              |
| OIDC_REDIRECT_ALLOWED_HOSTS                     | Allowed hosts for OIDC redirect url                                                                                               | []                                                      |
| OIDC_STORE_ID_TOKEN                             | Store OIDC token                                                                                                                  | true                                                    |
| OIDC_FALLBACK_TO_EMAIL_FOR_IDENTIFICATION       | faillback to email for identification                                                                                             | true                                                    |
| OIDC_ALLOW_DUPLICATE_EMAILS                     | Allow duplicate emails                                                                                                            | false                                                   |
| USER_OIDC_ESSENTIAL_CLAIMS                      | essential claims in OIDC token                                                                                                    | []                                                      |
| OIDC_USERINFO_FULLNAME_FIELDS                   | OIDC token claims to create full name                                                                                             | ["first_name", "last_name"]                             |
| OIDC_USERINFO_SHORTNAME_FIELD                   | OIDC token claims to create shortname                                                                                             | first_name                                              |
| ALLOW_LOGOUT_GET_METHOD                         | Allow GET logout (CSRF-unsafe, keep off)                                                                                          | false                                                   |
| LLM_CONFIGURATION_FILE_PATH                     | Path to the LLM configuration JSON file. See [LLM Configuration](llm-configuration.md) for details                                | <BASE_DIR>/conversations/configuration/llm/default.json |
| LLM_DEFAULT_MODEL_HRID                          | HRID of the model used for conversations                                                                                          | default-model                                           |
| LLM_SUMMARIZATION_MODEL_HRID                    | HRID of the model used for summarization                                                                                          | default-summarization-model                             |
| DOCUMENT_CONTEXT_BUDGET_RATIO                   | Fraction of `max_token_context` for inlined conversation documents; `(1 - ratio)` is the conversation history share that gates summarization (security buffer subtracted from each afterwards). One knob, two mechanisms - they cannot be tuned independently. See [attachments.md](attachments.md) | `0.5`                                                   |
| DOCUMENT_CONTEXT_SECURITY_BUFFER_TOKENS         | Tokens subtracted from each of the document and history budgets independently                                                              | `1000`                                                  |
| CONVERSATION_SUMMARY_CONTEXT_MESSAGES           | Target `ModelMessage` count kept after a conversation summary; up to one complete turn more when the window is aligned to a user message, fewer when over the history budget (use an even value). See [attachments.md](attachments.md) | `10`                                                    |
| CONVERSATION_SUMMARY_MAX_TOKENS                 | Max tokens for the conversation summarization LLM output                                                                                        | `2048`                                                  |
| AI_API_KEY                                      | AI API key to be used for the default provider (used in default LLM configuration, not for production use)                        |                                                         |
| AI_BASE_URL                                     | OpenAI compatible AI base URL (used in default LLM configuration, not for production use)                                         |                                                         |
| AI_MODEL                                        | AI Model name to use (used in default LLM configuration, not for production use)                                                  |                                                         |
| AI_AGENT_INSTRUCTIONS                           | Base instruction for the AI agent (used in default LLM configuration, not for production use)                                     | You are a helpful assistant. Wrap formulas...           |
| AI_AGENT_TOOLS                                  | List of enabled tools for the agent (used in default LLM configuration, not for production use)                                   | []                                                      |
| STAAN_EXCLUDE_DOMAINS                           | Comma-separated domains sent as `exclude_domains` on every Staan search (max 20, lowercase, no scheme or `www.`). Any value (e.g. `example.invalid`) routes Staan to its fresher index; unset, no filter is sent, see [Staan web search](tools/web_search_staan.md#why-a-placeholder-domain-filter) |                                                         |
| LLM_MAX_OUTPUT_TOKENS_PER_MESSAGE               | Maximum number of output tokens the LLM can generate per message. When reached, the response is truncated and the user is notified. A response cut off before any text (e.g. a reasoning model) shows only the notice. `0` disables the limit. Servers that ignore `max_completion_tokens` need a profile flag, see [LLM configuration](llm-configuration.md#model-profile). | 0                                                       |
| MCP_CONNECTORS_FILE_PATH                        | Path to the MCP connectors JSON file. An example is provided in src/helm/env.d/common/configuration/mcp/demo.json. See [Declaring a connector](tools.md#declaring-a-connector) | <BASE_DIR>/conversations/configuration/mcp/default.json |
| CONVERSION_API_ENDPOINT                         | Conversion API endpoint                                                                                                           | convert-markdown                                        |
| CONVERSION_API_CONTENT_FIELD                    | Conversion api content field                                                                                                      | content                                                 |
| CONVERSION_API_TIMEOUT                          | Conversion api timeout                                                                                                            | 30                                                      |
| CONVERSION_API_SECURE                           | Require secure conversion api                                                                                                     | false                                                   |
| LOGGING_LEVEL_LOGGERS_ROOT                      | default logging level (including `chat`), see [logging](logging.md). options are "DEBUG", "INFO", "WARN", "ERROR", "CRITICAL"     | INFO                                                    |
| LOGGING_LEVEL_LOGGERS_APP                       | logging level of the `core` package. options are "DEBUG", "INFO", "WARN", "ERROR", "CRITICAL"                                     | INFO                                                    |
| LOGGING_LEVEL_LOGGERS_SECURITY                  | security events logging level. options are "DEBUG", "INFO", "WARN", "ERROR", "CRITICAL"                                           | INFO                                                    |
| DJANGO_CSRF_TRUSTED_ORIGINS                     | CSRF trusted origins                                                                                                              | []                                                      |
| REDIS_URL                                       | cache url                                                                                                                         | redis://redis:6379/1                                    |
| CACHES_DEFAULT_TIMEOUT                          | cache default timeout                                                                                                             | 30                                                      |
| CACHES_KEY_PREFIX                               | The prefix used to every cache keys.                                                                                              | conversations                                           |
| CACHES_SOCKET_CONNECT_TIMEOUT                   | Seconds to wait for a connection to the cache Redis (0 uses CACHES_SOCKET_TIMEOUT)                                                | 0.5                                                     |
| CACHES_SOCKET_TIMEOUT                           | Seconds to wait for a cache Redis reply before failing (0 disables)                                                               | 1                                                       |
| THEME_CUSTOMIZATION_FILE_PATH                   | full path to the file customizing the theme. An example is provided in src/backend/conversations/configuration/theme/default.json | BASE_DIR/conversations/configuration/theme/default.json |
| THEME_CUSTOMIZATION_CACHE_TIMEOUT               | Cache duration for the customization settings                                                                                     | 86400                                                   |
| DOCS_BASE_URL                                   | Base URL of the La Suite Docs instance. Enables the "Edit in Docs" feature (the button only appears when set). Requires `OIDC_STORE_ACCESS_TOKEN=true`. See [Interoperability](interoperabilities.md). |                                                         |
| DOCS_API_TIMEOUT                                | Timeout (seconds) for HTTP calls to the Docs external API                                                                          | 30                                                      |
| DOCS_LINKS_MAX_PER_MESSAGE                      | Maximum number of Docs links read per user message when `FEATURE_FLAG_DOCS_LINK_FETCHING` is on; the model is told the extra links were not read. See [Interoperability](interoperabilities.md#read-a-docs-link). | 5 |
| FEATURE_FLAG_WEB_SEARCH                         | Let the model search the web (`DISABLED`, `DYNAMIC` or `ENABLED`). Also requires a web search tool in the model's LLM configuration and its API key (`BRAVE_API_KEY` or `STAAN_API_KEY`). See [Tools](tools.md) | DISABLED                                                |
| FEATURE_FLAG_DOCUMENT_UPLOAD                    | Let users attach documents, searched with RAG (`DISABLED`, `DYNAMIC` or `ENABLED`). Requires `ALBERT_API_KEY` (default Albert parser and RAG backend). Parser, OCR and RAG settings (`RAG_DOCUMENT_PARSER`, `OCR_MODEL`, `RAG_DOCUMENT_SEARCH_BACKEND`…) are listed in [Attachments](attachments.md#environment-variables) | DISABLED                                                |
| FEATURE_FLAG_PRESENTATION_GENERATION            | Let the model generate presentations (`DISABLED`, `DYNAMIC` or `ENABLED`). See [Presentations](presentations.md)                  | DISABLED                                                |
| FEATURE_FLAG_DATAGOUV_CONNECTOR                 | Let the model query data.gouv.fr (`DISABLED`, `DYNAMIC` or `ENABLED`). See [Tools](tools.md)                                     | DISABLED                                                |
| FEATURE_FLAG_DOCS_LINK_FETCHING                 | Read the Docs documents whose links users paste (`DISABLED`, `DYNAMIC` or `ENABLED`). Requires `DOCS_BASE_URL` and `FEATURE_FLAG_DOCUMENT_UPLOAD`, and the `formatted_content` action allowed in Docs' `EXTERNAL_API`. See [Interoperability](interoperabilities.md#read-a-docs-link). | DISABLED |
| FEATURE_FLAG_PROJECT_SHARING                    | Let users share their projects (`DISABLED`, `DYNAMIC` or `ENABLED`). Checked on the person sharing: it gates the Share entry, adding and inviting people, and user search. Being invited, using a shared project and leaving it work without it. | DISABLED |
| FEATURE_FLAG_VOICE_PROMPT                       | Who can dictate their prompt: `ENABLED` (everyone), `DYNAMIC` (per user, via PostHog) or `DISABLED`. Also needs `VOICE_PROMPT_TRANSCRIPTION_HRID` | disabled |
| PROJECT_MAX_MEMBERS                             | Maximum number of people on a project (owners, admins and members; pending invitations count too, expired ones do not). Staff adding users in the Django admin are not capped. | 100 |
| PROJECT_INVITATION_VALIDITY_DURATION            | How long an invitation to a project can be accepted, in seconds. An expired invitation is not converted when its account is created; it stays listed for the project's admins to cancel, and is deleted after `PROJECT_INVITATION_RETENTION_DAYS`. | 604800 (7 days) |
| PROJECT_INVITATION_RETENTION_DAYS               | Days an expired invitation stays listed for the project's admins before it is deleted, by the purge that `PROJECT_INVITATIONS_PURGE_CRON` schedules. | 30 |
| OIDC_ALLOWED_ROLES                              | Comma-separated roles; restrict login to users whose OIDC roles claim (see `OIDC_ROLES_CLAIM`) contains one of them. Empty disables. See "Access control modes" below. | [] (empty, disabled)                                    |
| OIDC_ROLES_CLAIM                                | Name of the userinfo claim holding the roles checked against `OIDC_ALLOWED_ROLES` (e.g. `proconnect:roles` with Mon compte)      | roles                                                   |
| OIDC_ALLOWED_EMAIL_DOMAINS                      | Comma-separated email domains; restrict login to users whose email domain matches one of them (`example.org` exact, `*.example.org` any subdomain). Empty disables; an invalid entry fails at boot. See "Access control modes" below. | [] (empty, disabled) |
| API_ATTACHMENT_UPLOAD_THROTTLE_RATE             | Rate limit on the attachment upload endpoint, per user                                                                            | 60/minute                                               |
| API_ATTACHMENT_AUTH_THROTTLE_RATE               | Rate limit on the attachment authorization endpoint, per user                                                                     | 60/minute                                               |
| API_FILE_STREAM_THROTTLE_RATE                   | Rate limit on the file streaming endpoint, per user                                                                               | 60/minute                                               |
| API_CONVERSATION_CREATE_HOURLY_THROTTLE_RATE    | Hourly limit on conversation creation, per user. See [Rate limiting](#rate-limiting)                                              | 20/hour                                                 |
| API_CONVERSATION_CREATE_DAILY_THROTTLE_RATE     | Daily limit on conversation creation, per user. See [Rate limiting](#rate-limiting)                                               | 100/day                                                 |
| API_PROJECT_CREATE_HOURLY_THROTTLE_RATE         | Hourly limit on project creation, per user. See [Rate limiting](#rate-limiting)                                                   | 10/hour                                                 |
| API_PROJECT_CREATE_DAILY_THROTTLE_RATE          | Daily limit on project creation, per user. See [Rate limiting](#rate-limiting)                                                    | 100/day                                                 |
| API_PROJECT_SHARE_HOURLY_THROTTLE_RATE          | Hourly limit on adding people to projects, per user. See [Rate limiting](#rate-limiting)                                          | 20/hour                                                 |
| API_PROJECT_SHARE_DAILY_THROTTLE_RATE           | Daily limit on adding people to projects, per user. See [Rate limiting](#rate-limiting)                                           | 100/day                                                 |
| API_VOICE_PROMPT_HOURLY_THROTTLE_RATE           | Hourly limit on voice prompt transcriptions, per user | 30/hour |
| API_VOICE_PROMPT_DAILY_THROTTLE_RATE            | Daily limit on voice prompt transcriptions, per user | 200/day |
| SECURE_HSTS_SECONDS                             | HSTS max-age in seconds (Production)                                                                                              | 31536000                                                |
| SECURE_HSTS_INCLUDE_SUBDOMAINS                  | add includeSubDomains to the HSTS header: binds every subdomain of the host to https (Production)                                 | false                                                   |
| SECURE_HSTS_PRELOAD                             | add preload to the HSTS header, required to submit the domain to the browsers' preload list (Production)                          | false                                                   |
| CONTENT_SECURITY_POLICY_DIRECTIVES              | Content-Security-Policy directives of the backend responses, as a Python dict literal, not JSON (e.g. `{"default-src": ["'self'"], "upgrade-insecure-requests": True}`) | every directive set to 'none'                           |
| CONTENT_SECURITY_POLICY_EXCLUDE_URL_PREFIXES    | Comma-separated URL prefixes served without Content-Security-Policy (e.g. `/admin,/other`)                                        | /admin                                                  |
| RATE_LIMIT_ADMIN_LOGIN_FAILURE_LIMIT            | failed Django admin logins before the account and the IP are locked out                                                           | 5                                                       |
| RATE_LIMIT_ADMIN_LOGIN_COOLOFF_HOURS            | duration of a Django admin lockout, in hours (unlock early with `manage.py axes_reset_username <username>` for an account and `manage.py axes_reset_ip <ip>` for an IP) | 0.25                                                    |

Feature flags (`FEATURE_FLAG_*`) are set through environment variables: `ENABLED` or `DISABLED` for everyone, or `DYNAMIC` to let PostHog decide per user.

## Secrets from files

These secrets can be read from a file instead of the environment, for instance a mounted
Kubernetes secret: set the variable name suffixed with `_FILE` to the path of the file
(`DJANGO_SECRET_KEY_FILE=/run/secrets/django-secret-key`). The file wins over the plain
variable when both are set.

`DJANGO_SECRET_KEY`, `DB_PASSWORD`, `AWS_S3_ACCESS_KEY_ID`, `AWS_S3_SECRET_ACCESS_KEY`,
`DJANGO_EMAIL_HOST_PASSWORD`, `OIDC_RP_CLIENT_SECRET`, `OIDC_STORE_REFRESH_TOKEN_KEY`,
`AI_API_KEY`, `ALBERT_API_KEY`, `BRAVE_API_KEY`, `STAAN_API_KEY`, `BREVO_API_KEY`,
`LANGFUSE_SECRET_KEY` and `PROMETHEUS_API_KEY`.


## Access control

Access can be gated on the OIDC role claim and/or the email domain:

- **OIDC role** (`OIDC_ALLOWED_ROLES=<role>`): only users whose OIDC roles claim
  (`roles` by default, set by `OIDC_ROLES_CLAIM`) contains one of the listed roles can sign in; everyone else is redirected to the
  access-denied page. As a fallback, addresses on the access-bypass email allow-list
  (Django admin, *Access bypass emails*) are let in without the role. The role is
  re-checked on every login, so revoking it in the IdP blocks the user immediately.
- **Email domain** (`OIDC_ALLOWED_EMAIL_DOMAINS=*.gouv.fr`): only users whose `email`
  claim belongs to one of the listed domains can sign in. `example.org` matches that
  exact domain, `*.example.org` any of its subdomains (but not `example.org` itself).
  The access-bypass email allow-list applies here too. When combined with
  `OIDC_ALLOWED_ROLES`, users must satisfy both.
- **Open (no gate)**: leave `OIDC_ALLOWED_ROLES` and `OIDC_ALLOWED_EMAIL_DOMAINS` empty
  (the default); any user the IdP authenticates can sign in.

The activation-code gate that used to be configured here has been removed. The
`activation_codes` Django admin section survives read-only so past redemptions stay
consultable.


## Rate limiting

Conversation and project creation are each bounded by **two** limits at once, an
hourly one and a daily one: both must allow a request for it to go through. A single
rate cannot express both, and the two answer different questions - the hourly rate
stops a runaway client or a retry loop, while the daily rate bounds how much a single
account can accumulate in the database over time. Raising one without the other only
moves the ceiling.

Values use the Django REST framework format, `<number>/<period>`, where the period is
one of `second`, `minute`, `hour` or `day`. Counting is per authenticated user and
stored in Redis, so the limits hold across every backend replica.

For conversations and projects, only creation is limited. Reading conversations,
renaming them and posting new messages to an existing one are unaffected, so a user who reaches the limit keeps full use of the
conversations they already have and is only stopped from opening new ones (HTTP 429,
with a `Retry-After` header).

Adding people to projects is bounded the same way, by an hourly and a daily limit.
Every person added or invited gets an email, so these limits bound the emails a single
account can send to addresses of its choice.

Voice prompt transcriptions also have an hourly and a daily limit, because each one
costs speech recognition time on the shared provider. A recording refused for its format
or size does not count, and a user who reaches the limit can still type their messages.

Rates are read when the process starts, so changing one of these variables takes effect
on the next restart of the backend.


## conversations-frontend image

These are the environment variables you can set to build the `conversations-frontend` image.

Depending on how you are building the front-end application, this variable is used in different ways.

If you want to build the Docker image, this variable is used as an argument in the build command.

Example:

```
docker build -f src/frontend/Dockerfile --target frontend-production --build-arg API_ORIGIN=https://mybackend.example.com conversations-frontend:latest
``` 

If you want to build the front-end application using the yarn build command, you can edit the file `src/frontend/apps/conversations/.env` with the `NODE_ENV=production` environment variable and modify it. Alternatively, you can use the listed environment variables with the prefix `VITE_`.

Example:

```
cd src/frontend/apps/conversations
VITE_API_ORIGIN=https://mybackend.example.com yarn build
```

| Option                                          | Description                                                                        | default                                                 |
|-------------------------------------------------|------------------------------------------------------------------------------------| ------------------------------------------------------- |
| API_ORIGIN                                      | backend domain - it uses the current domain if not initialized                     |                                                         |
| PRODUCT_NAME                                    | to change the default product name displayed in frontend                           | Conversations                                           |
