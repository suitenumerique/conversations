# Changelog

All notable changes to this project will be documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.0.0),
and this project adheres to
[Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [Unreleased]

### Added

- ✨(back) declare MCP connectors in a JSON file (MCP_CONNECTORS_FILE_PATH)
- ✨(back) add a RAG eval of the agent on any dataset (make rag-eval)
- ✨(back) fail the deployment on a bad connector declaration
- ✨(back) add member, admin and owner roles on projects
- ✨(back) add, change and remove project accesses, leave a project
- ✨(back) score the expected spans in the RAG eval
- ✨(back) search users and invite people to a project by email
- ✨(front) add project settings modal with tabs and per-role views
- ✨(front) share a project with people, with roles and invitations
- ✨(back) delete project invitations 30 days after they expire
- ✨(front) let users dictate their prompt

### Changed

- 🚸(front) enhance Markdown response display
- 🔧(back) set document search method, threshold and result count by env
- ⬆️(front) move to the La Suite ui-components library
- ➖(front) use icons from La Suite instead of Material Symbols
- 💄(front) markdown css enhancement
- 🔧(back) require DJANGO_EMAIL_URL_APP unless project sharing is disabled
- 💄(back) adopt the La Suite email layout
- 🔧(back) name the instance in emails with DJANGO_EMAIL_APP_NAME
- 🚸(front) always show the web search button next to the + menu
- 🚸(back) make the assistant explain web search in user terms
- 🐛(back) tell the model if web search is on for the current message
- 🚸(all) tell users when their model cannot search the web
- 💄(front) hide redundant horizontal rules in answers

### Removed

- 🔥(back) DATAGOUV_CONNECTOR_* settings: declare data.gouv in the
  connectors file with the `datagouv` slug (see
  docs/tools.md#upgrading-from-datagouv_connector_)
- 🚸(back) keep conversations when their project is deleted

### Security

- 🔒️(back) block reading files of other conversations via crafted URLs
- 🔒️(front) show images in answers as links to prevent data leaks
- 🔒️(dependencies) upgrade parse5 to 8.1.1 (CVE-2026-133245)
- 🔒️(dependencies) upgrade pypdf to 7.4.0 (CVE-2026-150312)
- 🔒️(dependencies) upgrade sqlparse to 0.6.1 (CVE-2026-112307/59894)

### Fixed

- 🐛(helm) show system check errors in the migrate job instead of
  waiting forever for the database
- 🐛(front) bring the first question sent after a reload to the top
- 🐛(front) keep the loader under the question until the answer starts
- 🐛(front) render one-line display formulas after a list or a quote
- 🐛(front) say an answer was interrupted as soon as it is stopped
- ⬆️(front) dedupe vite in the lockfile
- 🐛(front) show horizontal rules in answers as lines, not dots
- ♿️(front) focus the model in use when the model selector opens
- 🐛(front) keep the input in place while a conversation loads
- 🐛(back) merge repeated separators when exporting to Docs
- 🐛(back) delete decks and files with their conversation on every delete path
- 👷(ci) rebuild the mail templates when their sources change
- 🐛(front) keep a code block whole when the answer ends with it

## [0.0.32] - 2026-12-14

### Added

- ✨(back) build a ConnectorDefinition from a declaration
- ✨(back) run several connectors in one turn
- ✨(back) restrict sign-in to allowed email domains

### Changed

- ♻️(back) replace DataGouvConnector with a generic UserConnector
- 🔧(back) make the chat request body size limit configurable
- ♻️(back) hold a turn's connectors in TurnConnectors
- ⬆️(back) upgrade pydantic-ai to 2.77
- ⚡️(chat) send only the new message, not the whole conversation
- ♻️(back) build presentations in a Celery task
- ⚡️(front) drastically reduce re-renders #1145

### Fixed

- 🐛(back) cite each source once per turn, Docs documents by URL #982
- 🚸(front) show the title of a Docs document in the sources
- 🔧(helm) fix the storage hostname of uploads in the local Tilt stack
- 🐛(front) return to the requested page after login
- 🐛(front) start a new conversation when the current one was deleted
- 🐛(front) fix when the scroll-down button shows and how fast it scrolls
- 📝(back) document the variables local uploads and feature flags need #1024
- 🔧(helm) use the tracked LLM configuration in the local Tilt stack

### Security

- 🔒️(oidc) refuse GET logout by default (ALLOW_LOGOUT_GET_METHOD)
- ⬆️(front) upgrade cross-spawn to 7.1.2 (CVE-2026-137199)
- 🔒️(back) serve generated slide decks through the media proxy
- ⬆️(back) upgrade lxml-html-clean to 0.4.7 (CVE-2026-141555, 141556)
- ⬆️(front) upgrade minimatch, vitest, glob and other dev deps for CVEs
- ⬆️(mail) upgrade mjml to 5.4.1 to drop vulnerable html-minifier
- ⬆️(docker) upgrade Python base image to 3.14.10 (6 CPython CVEs)
- ⬆️(back) upgrade django to 5.2.20 (9 CVEs)

## [0.0.31] - 2026-12-01

### Changed

- ♻️(back) describe a connector as a ConnectorDefinition
- ⬆️(front) upgrade javascript dependencies and fix CVEs
- ⬆️(back) upgrade python dependencies
- ➖(front) draw the loading spinner as an svg and drop lottie-react
- ⬆️(front) upgrade nginx base image to alpine3.24

### Removed

- 🔥(back) drop the unused raw copy of the messages sent by the frontend

## [0.0.30] - 2026-11-30

### Added

- ✨(back) read La Suite Docs documents from pasted Docs links
- 🔊(back) correlate Sentry, Langfuse and logs through the request id
- 📝(project) add publiccode.yml
- ✨(back) build slide decks from attached documents at the requested length
- ✨(back) build a generated slide deck out of the user's own pptx
- ✨(back) restyle and edit a generated slide deck from the conversation
- 🔒️(front) add security headers to frontend responses
- ✨(front) add a copy button to user messages

### Changed

- ♻️(back) move the generic connector code into chat/connectors
- 🔨(project) bump backend, publiccode and changelog on release
- 📝(doc) redraw the architecture diagram
- ⚡️(back) speed up the sidebar conversation list
- ⚡️(back) speed up the job that de-indexes inactive collections
- 🚸(front) make the whole sidebar row clickable
- ⬆️(back) upgrade python dependencies
- ⬆️(front) upgrade javascript dependencies
- 🚸(front) shorten and shrink the model error message
- ⚡️(back) re-index conversations in a Celery task

### Fixed

- 🐛(back) allow routing Staan searches to its fresher index
- 🐛(back) list pasted Docs links that were read as sources of the answer
- 🔒️(back) match emails ignoring the ASCII case only
- 🐛(back) stop claiming a template or style was applied to a slide deck
- 🔒️(back) keep untrusted text inside its summary prompt blocks
- ✅(back) scope the admin stored size test to its own rows
- 🐛(front) show the thinking spinner whenever the answer is not moving
- 🐛(front) translate the user menu in the user's language
- 🐛(front) read the terms of service link from the theme customization

## [0.0.29] - 2026-11-15

### Added

- ✨(front) draw spreadsheet query charts
- ✨(back) chart spreadsheet query results on request
- ✨(back) add a calculator tool for exact arithmetic
- 💬(front) show a calculating label while the calculator runs
- ✨(back) make the OIDC roles claim name configurable
- ✨(back) analyze csv and xlsx attachments with a structured query tool

### Removed

- 🔥(helm) remove unused console handler log level variable

### Changed

- ⬆️(back) upgrade python dependencies and fix CVEs
- ⬆️(front,mail) upgrade dependencies and fix CVEs
- ♻️(back) split the agent service into turn modules
- 🔊(back) log structured JSON lines in production

### Fixed

- 💄(front) align the DataGouv item in the input menu
- 🔒️(back) keep emails, urls and document names out of the logs
- 🐛(back) store csv uploads detected as plain text as csv

## [0.0.28] - 2026-11-03

### Changed

- 🔧(renovate) schedule dependency updates on sunday

### Added

- ✨(back) add opt-in output token limit per message
- 🔒️(back) lock out repeated failed admin logins
- 🔒️(back) require strong admin passwords and hash them with Argon2
- 🔒️(back) add a Content-Security-Policy to backend responses
- ✨(back) read secrets from files
- ✨(back) add an OpenAI-compatible OCR parser for PDF documents

### Changed

- 🔒️(back) raise HSTS to one year, make subdomains and preload opt-in
- 🔒️(back) require https for OIDC redirects in production

### Changed

- 🔒️(back) upgrade authlib, dnspython and pypdf to fix CVEs
- ⬆️(back,front) upgrade minor and patch dependencies

### Fixed

- 🐛(back) keep parsed conversation documents out of the Celery result backend
- 🐛(back) accept list content in non-streaming Albert responses
- 🐛(back) stop losing chat turns when a document contains NUL characters
- 🐛(ci) key the Playwright browser cache on the Ubuntu release
- 🔇(back) log tool retries as warnings, keep the cause on exhaustion
- 🐛(back) skip filing a turn whose conversation was deleted
- 🐛(oidc) log in the active user when several users share an email
- 🐛(frontend) keep chat working in older browsers

## [0.0.27] - 2026-10-28

### Changed

- 🔒️(front) upgrade undici and zod to fix CVE-2026-109869 and CVE-2023-54404
- 🔒️(back) upgrade pypdf to 6.21.2 to fix DoS CVEs
- 💬(front) reword the message shown while project files are processed

### Fixed

- 🐛(back) add socket timeouts to the Redis cache and Celery clients

## [0.0.26] - 2026-10-22

- ✨(back) add opt-in prometheus metrics on `/metrics`
- ✨(back) measure model requests, chat streams and outgoing calls
- ✨(helm) add a ServiceMonitor and a PodMonitor for the backend metrics
- 📝(project) add pull request and AI usage policy
- ✨(back) make the Sentry backend traces sample rate configurable
- ✨(helm) serve a custom robots.txt from the frontend

### Changed

- 🔒️(front) upgrade dompurify to 3.4.17 to fix security issues
- 🔒️(back) upgrade djangorestframework to 3.18.3 to fix security issues
- 🔒️(back) upgrade brotli to fix CVE-2026-111497
- 🔒️(back) upgrade certifi and pillow to fix CVEs
- 🔧(docker) replace maildev with mailcatcher like other La Suite projects
- ⬆️(dependencies) upgrade back-end and front-end dependencies
- ⬆️(back) upgrade pydantic-ai to 2.52.0 and switch to httpx2
- 💄(back) change high traffic wording and lower alert level

### Fixed

- 🐛(back) keep the original file of a document attached to a conversation
- 💄(front) add margin-top for the carbon impact module.
- ⚡️(front) disable posthog-js periodic feature flag reloads
- 🐛(front) avoid stale pages and blank screens after a deploy
- 🐛(front) ask to reload when a new version has been deployed
- 🐛(ci) remove the shell default suffix from the DOCKER_USER build argument

### Security

- 🔒️(project) keep user prompts out of logs and telemetry
- 🔒️(docker) bind dev compose ports to localhost only

## [0.0.25] - 2026-10-01

### Added

- ✨(back) run model-health poll and de-index as celery beat tasks
- ✨(back) add the data.gouv connector for a beta cohort
- ✨(back) add Staan web search tool
- ✨(front) let users activate or force the DataGouv connector
- 🔧(evals) add run_evals management command

### Changed

- ✨(front) replace input actions with a + dropdown menu
- 🔧(project) replace MinIO with RustFS for local development and CI
- ⬆️(dependencies) update front and mail dependencies and remove unused ones
- ⬆️(dependencies) upgrade pyjwt to 2.14.0
- ⬆️(dependencies) upgrade urllib3 to 2.8.0
- ⚡️(front) read the cached config once per page load i/o on every render

### Removed

- 🔥(helm) remove the model-health and de-index CronJobs

### Fixed

- 🐛(back) keep a turn that is interrupted by appending it as it is produced
- 🚸(front) wait for an answer still generating after leaving the conversation
- ✅(back) make the project list query counts independent of test order
- 👷(ci) pull the MinIO images from quay.io instead of Docker Hub
- 🐛(ci) fix the CHANGELOG check failing when a pull request is opened
- 🐛(back) replace whitenoise with servestatic for async-capable serving
- 🐛(attachments) accept markdown uploads with a missing or generic mime type

## [0.0.24] - 2026-09-08

### Fixed

- 🐛(front) fix translation hide source

## [0.0.23] - 2026-09-07

### Added

- 💄(settings) move analytics settings to general
- 📈(posthog) track projects, Docs export, summarization and co2 footprint
- 👷(ci) audit GitHub Actions workflows with zizmor on push and pull request
- 🔒️(back) throttle conversation and project creation per user
- 🚸(front) explain the wait when a creation rate limit is reached

### Changed

- ⬆️(back) migrate to pydantic-ai 2.x
- 🏗️(front) migrate the frontend from Next.js to Vite and React Router
- 🏗️(front) rename frontend build var from the NEXT_PUBLIC_ prefix to VITE_
- 💬(back) rewrite the default agent instructions and tool descriptions
- 💄(front) correct icon Docs button
- ♻️(back) use httpx as the single HTTP client for outbound calls
- ⬆️(back) update django, pypdf, sqlparse and pydantic-settings
- 🔒️(ci) pin CI actions and installed packages to immutable versions
- ⚡️(ci) run e2e tests in parallel across browsers and shards
- ✨(back) sort conversations by stored size in the admin list
- 🚸(back) show 200 conversations per admin list page for bulk actions
- ♻️(back) split the settings module into per-domain configuration mixins
- ⬆️(chat) upgrade the Vercel AI SDK from v4 to v5

### Fixed

- 🐛(front) fix the frontend dev container failing to start
- 🐛(back) read the OIDC_CREATE_USER setting from its documented env var

### Removed

- 🔥(back) remove the unused Albert web search manager and its tool
- 🔥(back) remove the unused RAG_WEB_SEARCH_PROMPT_UPDATE setting
- 🔥(back) remove the unused Tavily web search tool
- 🔥(back) remove the activation code gate, keeping past records for history
- 🔥(back) remove the unused text streaming protocol

## [0.0.22] - 2026-08-10

### Added

- ✨(conversation) summarize messages

### Changed

- ⚡️(back) add users to the Brevo follow-up list only at signup
- ✨(back) list conversation files on the admin conversation page
- ⚡️(back) speed up the admin conversation list page
- ♻️(back) parse PDFs through the current Albert OCR endpoint
- ⬆️(dependencies) update dependencies and pin CVE-affected packages

### Removed

- 🔥(back) remove the unused Albert RAG document search module

## [0.0.21] - 2026-07-28

### Changed

- ⬆️(dependencies) update pypdf and next

### Fixed

- 🐛(back) align Albert RAG document upload and search with the current API

## [0.0.20] - 2026-07-23

### Added

- 💄(front) add tooltip co2
- ✨(back) add slide deck generation tool
- ✨(back) add model fallback mechanism
- ✨(back) add celery for running background tasks
- 🧱(helm) add celery worker and beat deployments
- ✨(front) add "Edit in Docs" action to export a message to Docs
- 🔒(back) guard parsing against decompression bombs and oversized PDFs

### Changed

- ♻️(back) split chat views and replace hardcoded strings with constants
- 💄(front) change 404 illustration
- ✨(back) process project files asynchronously with indexing state
- ⚡️(back) process conversation files asynchronously off the request worker
- ⬆️(dependencies) update dependencies and pin CVE-affected packages
- ♻️(front) consolidate input chat banners into a reusable component
- ⬆️(dependencies) drop unused pydantic-ai extras
- 💬(back) use a generic localised timestamped title for Docs exports
- ⬆️(front) pin sharp to a libvips patched against GHSA-f88m-g3jw-g9cj

### Fixed

- 🐛(front) prevent app crash for users without a full name or email
- 🐛(front) refresh the conversation title in the collapsed left panel

### Removed

- 🔥(back) remove the Find RAG backend and its FIND_API_* settings

## [0.0.19] - 2026-06-24

### Changed

- 🔧(dependencies) bump backend to Python 3.14 and update pinned dependencies
- ⬆️(dependencies) update front and mail dependencies
- ♻️(front) source the home documentation link from config
- 💄(front) use "L'Assistant" as the default product name

### Fixed

- 🐛(front) keep the app open when using the contact link
- 💄(front) use semantic warning color for banner icon
- ✨(back) handle 404 during deletion as successful de-indexing

## [0.0.18] - 2026-06-12

### Added

- ✨(back) add cron job to poll Albert models health
- ✨(back) de-index inactive collections and reindex in conversation
- ✨(back) rate-limit chat with a model-health-aware token cooldown
- ✨(backend) add sliding window history processor
- ✨(banner) add dynamic health banners
- ✨(frontend) display specific error when document parsing fails

### Changed

- 🧱(helm) bump chart to v0.0.6
- 🚸(front) replace help button with a dropdown menu
- 🔒️(back) restrict sign-in to users with an allowed OIDC role
- ♻️(back) rename model health status "orange" to "yellow"
- 🚸(front) explain the attachment size limit when an upload fails

### Fixed

- 🐛(helm) stop job pods from matching the backend disruption budget
- 🐛(front) use the browser language for the default UI on first load
- 💄(settings modal) updated the settings modal size

## [0.0.17] - 2026-06-02

### Added

- ✨(maintenance) add maintenance mode

### Changed

- 🔒️(front) disable yarn install scripts in docker build
- ⬆️(dependencies) update back and front dependencies
- 🚸(back) improve chat admin filtering, search and display columns

### Fixed

- 🐛(backend) remove user list endpoint

### Added

- ✨(frontend): display specific error when LLM provider is down

## [0.0.16] - 2026-05-21

### Added

- ✨(sources) add source panel
- ✨(onboarding) add onboarding modal
- ✨(back) add ODT parsing support
- ✨(back) add self-documentation tool
- ✅(front) add tests for SourceItem component
- ✨(documents) make document context hybrid
- 🐛(fix) add prevent_url_hallucination instruction to ConversationAgent
- ✨(projects) handle project files for RAG search
- ✨(banner) configurable banner with level, title, content and start/end

### Changed

- ✨(settings) new settings modal
- ✨(front) allow typing while LLM is generating a response
- 🐛(fix) source links should open a new tab
- 💄(ui) codeblock light mode
- ⬆️(dependencies) update back and front dependencies
- 💄(ui) new header
- ✨(back) add debug mode setup for local development
- ⬆️(dependencies) update pydanticai and related dependencies
- ⚙️(back) get carbon data from albert api provider
- ✨(tools): update descriptions
- ✨(auth) add silent OIDC login
- ⬆️(back) upgrade lxml and pypdf
- ✨(back) set allow_smart_web_search to False for all users
- ✨(back) make allow_conversation_analytics user setting readonly in admin
- 🚸(front) switch to new conversation when creating a project

### Fixed

- 💬(onboarding) fix wording step 1 img
- 🐛(fix) new conversation in project button max size
- 💄(ui) little fix margin top
- 💄(ui) review ui for part of the project
- 🐛(fix) Fix streaming crash with OpenAI-compatible APIs
- 🐛(fix) strip thinking part for models without reasoning support
- ✨(dev) setup Tilt for local development
- 🐛(front) project modal now respects document-upload feature flag
- 🐛(back) self-doc tool no longer triggers on generic or document questions
- 🐛(backend) improve url hallucination instruction

## [0.0.15] - 2026-03-31

### Added

- ✨(back) add projects with custom LLM instructions
- ✨(front) projects management UI
- 🥚(front) add April Fools day prank

### Changed

- ⬆️(dependencies) upgrade Next.js 15 to 16, upgrade python dependencies
- ✨(front) rich text copy for Word/Docs paste

### Fixed

- 🐛(back) add missing color option for project colors
- 💄(project) ui fix project
- 💄(ui) ui fix button css
- 💄(ui) ui fix model selector css

## [0.0.14] - 2026-03-11

### Added

- ✨(user) allow disabling automatic internet search
- ✨(search) add searchModal and modify leftPanel
- ✨(waffle) hide the waffle if not fr theme
- ✨(front) allow pasting an attachment from clipboard
- ✨(array) temporarily adjust array

### Changed

- ⚡️(front) optimize streaming markdown rendering performance
- ⬆️(back) update pydantic-ai
- ♻️(chat) refactor AIAgentService for readability and maintainability
- 🚸(oidc) ignore case when fallback on email #281
- ⬆️(back) update pillow, django-pydantic-field, pypdf
- ♻️(front) migrate from ESLint 8 to ESLint 9 flat config
- ⬆️(back) update django and pypdf

### Fixed

- 💚(docker) vendor mime.types file instead of fetching from Apache SVN
- 🚑️(back) fix mime type for pptx
- 🐛(front) fix math formulas and carousel translations
- 🐛(helm) reverse liveness and readiness for backend deployment
- 🐛(front) fix dark mode styling on chat messages
- 🐛(front) fixed inverted toast for setting changes

## [0.0.13] - 2026-02-09

### Added

- 💄(front) ui fix : update ui-kit
- ✨(front) add persistent darkmode
- ✨(front) add ui kit #240
- 🧱(files) allow to use S3 storage without external access #849
- ✨(backend) add FindRagBackend #209
- ⬆️(back) update dependencies
- ✨(back) use adaptive parsing for pdf documents

### Changed

- 💄(darkmode) change color feedback button
- 🏗️(back) migrate to uv
- ♻️(front) optimize syntax highlighting bundle size

### Fixed

- 🐛(back) cast collection Ids to API expected types

## [0.0.12] - 2026-01-27

### Fixed

- ⚡️(front) performance improvements on chat input
- 💄(front) i18n and standardize pdf parsing display

### Removed

- 🔥(chat) consider PDF documents as other kind of documents #234

## [0.0.11] - 2026-01-16

### Changed

- 📦️(front) update react
- ✨(chat) generate and edit conversation title

### Fixed

- 🐛(e2e) fix test-e2e-chromium
- 🐛(back) fix system prompt compatibility with self-hosted models #200
- ⚰️(back) remove dead code and unused files
- 🐛(back) prevent tool call timeouts

### Removed

- 🔥(chat) remove thinking part from frontend #227

## [0.0.10] - 2025-12-15

### Added

- ✨(front) add retry button

### Fixed

- 🐛(front) fix long user messages
- 🐛(front) fix "Maximum update depth exceeded" error in Chat component
- 🐛(front) fix parsing documents display
- 🐛(front) fix opacity input in error
- 🐛(front) resolve React hydration errors
- 🚑️(user) allow longer short names #182

## [0.0.9] - 2025-11-17

### Added

- ✨(front) add code copy button
- ✨(RAG) add generic collection RAG tools #159

### Fixed

- 🔊(langfuse) enable tracing with redacted content #162

## [0.0.8] - 2025-11-10

### Fixed

- 🦺(front) Fix send prohibited file types
- 🐛(front) fix target blank links in chat #103
- 🚑️(posthog) pass str instead of UUID for user PK #134
- ⚡️(web-search) keep running when tool call fails #137
- ✨(summarize): new summarize tool integration #78

### Removed

- 🔥(posthog) remove posthog middleware for async mode fix #146

## [0.0.7] - 2025-10-28

### Fixed

- 🚑️(posthog) fix the posthog middleware for async mode #133

## [0.0.6] - 2025-10-28

### Fixed

- 🚑️(stats) fix tracking id in upload event #130

## [0.0.5] - 2025-10-27

### Fixed

- 🚑️(drag-drop) fix the rejection display on Safari #127

## [0.0.4] - 2025-10-27

### Added

- ♿️(a11y) improve accessibility #135
- 🌐(i18n) add dutch language #117

### Changed

- ⚡️(asgi) use `uvicorn` to serve backend #121

### Fixed

- 🐛(front) fix mobile source
- 🐛(attachments) reject the whole drag&drop if unsupported formats #123

## [0.0.3] - 2025-10-21

### Fixed

- 🚑️(web-search) fix missing argument in RAG backend #116

## [0.0.2] - 2025-10-21

### Added

- ✨(front) add drag'n drop file
- ✨(activation-codes) register users also on Brevo #98
- 📈(posthog) add `sub` field to tracking #95

### Changed

- 🔧(front) change links feedback tchap + settings popup
- 🐛(front) code activation fix session end #93
- 💬(wording) error page wording #102
- ⚡️(web-search) allow to override returned chunks #107
- 🐛(activation-codes) create contact in brevo before add to list #108
- ⚗️(summarization) add system prompt to handle tool #112

## [0.0.1] - 2025-10-19

### Changed

- 🎨(front) activation page footer
- 👷(front) change size small modal
- 🎨(front) retour ui global
- 👷(front) fix button scrollDown
- 💥(front) disable input when error occurred
- 👷(front) fix scroll
- 🐛(front) fix left panel status + fix scroll
- 🐛(llm) add is_active field and persist chat preference
- ✨(frontend) add LLM selection in chat input #53
- 🎨(front) fix width chat container
- 🎨(front) fix width chat container #55
- 🐛(front) fix button search web on new conversation
- 🎨(front) improvement search input scroll
- ✨(404) fix front 404 page
- ✅(chat) add frontend feature flags #29
- 🎨(front) change list attachment in chat
- 🎨(front) move emplacement for attachment
- 🎨(ui) retour ui sources files
- ✨(ui) fix retour global ui
- 🐛(fix) broken staging css
- 🎨(alpha) adjustment for alpha version
- ✨(ui) delete flex message
- ✅(front) add enabled/disabled conversation analysis
- 🎨(front) amelioration chat ux
- 🎨(front) global layout modification
- ✨(front) global layout UI
- ♻️(chat) rewrite backend using Pydantic AI SDK #4
- 🗃️(chat) enforce messages stored JSON format #6
- 🐛(chat) UI messages must have a unique identifier #6
- ✨(llm) allow configuration from JSON file #22
- 💥(agent) replace routing w/ tool calls #40
- 🧱(storage) upload the user documents into S3 #86

### Added

- 🎉(conversations) bootstrap backend & frontend #1
- ✨(web-search) add RAG capability to do web search #7
- ✨(chat) add document RAG on document uploaded by user #8
- ✨(backend) allow use to stop conversation streaming #14
- 🐛(agent) add the current date in the system prompt #18
- ✨(backend) add feature flags from posthog #13
- ✨(user) allow to use conversation data for analytics #23
- ✨(chat) enforce response in user language #24
- 📈(langfuse) add light instrumentation #26
- 🚑️(agent) allow Mistral w/ vLLM & tools #36
- ✨(web-search) add Brave search tool #47
- ✨(models) add mistral support & customization #51
- 🐛(web-search) add summarization to Brave results #58
- ✨(langfuse) allow user to score messages from LLM #6
- ✨(onboarding) add activation code logic for launch #62
- 💄(chat) add code highlighting for LLM responses #67

[unreleased]: https://github.com/suitenumerique/conversations/compare/v0.0.32...main

[0.0.32]: https://github.com/suitenumerique/conversations/compare/v0.0.31...v0.0.32

[0.0.31]: https://github.com/suitenumerique/conversations/compare/v0.0.30...v0.0.31

[0.0.30]: https://github.com/suitenumerique/conversations/compare/v0.0.29...v0.0.30

[0.0.29]: https://github.com/suitenumerique/conversations/compare/v0.0.28...v0.0.29

[0.0.28]: https://github.com/suitenumerique/conversations/compare/v0.0.27...v0.0.28

[0.0.27]: https://github.com/suitenumerique/conversations/compare/v0.0.26...v0.0.27

[0.0.26]: https://github.com/suitenumerique/conversations/compare/v0.0.25...v0.0.26

[0.0.25]: https://github.com/suitenumerique/conversations/compare/v0.0.24...v0.0.25

[0.0.24]: https://github.com/suitenumerique/conversations/compare/v0.0.23...v0.0.24

[0.0.23]: https://github.com/suitenumerique/conversations/compare/v0.0.22...v0.0.23

[0.0.22]: https://github.com/suitenumerique/conversations/compare/v0.0.22

[0.0.21]: https://github.com/suitenumerique/conversations/compare/v0.0.21

[0.0.20]: https://github.com/suitenumerique/conversations/compare/v0.0.20

[0.0.19]: https://github.com/suitenumerique/conversations/releases/v0.0.19

[0.0.18]: https://github.com/suitenumerique/conversations/releases/v0.0.18

[0.0.17]: https://github.com/suitenumerique/conversations/releases/v0.0.17

[0.0.16]: https://github.com/suitenumerique/conversations/releases/v0.0.16

[0.0.15]: https://github.com/suitenumerique/conversations/releases/v0.0.15

[0.0.14]: https://github.com/suitenumerique/conversations/releases/v0.0.14

[0.0.13]: https://github.com/suitenumerique/conversations/releases/v0.0.13

[0.0.12]: https://github.com/suitenumerique/conversations/releases/v0.0.12

[0.0.11]: https://github.com/suitenumerique/conversations/releases/v0.0.11

[0.0.10]: https://github.com/suitenumerique/conversations/releases/v0.0.10

[0.0.9]: https://github.com/suitenumerique/conversations/releases/v0.0.9

[0.0.8]: https://github.com/suitenumerique/conversations/releases/v0.0.8

[0.0.7]: https://github.com/suitenumerique/conversations/releases/v0.0.7

[0.0.6]: https://github.com/suitenumerique/conversations/releases/v0.0.6

[0.0.5]: https://github.com/suitenumerique/conversations/releases/v0.0.5

[0.0.4]: https://github.com/suitenumerique/conversations/releases/v0.0.4

[0.0.3]: https://github.com/suitenumerique/conversations/releases/v0.0.3

[0.0.2]: https://github.com/suitenumerique/conversations/releases/v0.0.2

[0.0.1]: https://github.com/suitenumerique/conversations/releases/v0.0.1
