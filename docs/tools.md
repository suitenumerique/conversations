# Tools for the Conversation Agent

The conversation agent can be extended with various tools that provide additional capabilities such as web search, 
weather information, and more. We currently only have web search tools, but more tools can be added as needed.
This document explains how to configure and use these tools.

## Overview

Tools are functions that the LLM can call during a conversation to access external data or perform specific actions. 
The agent decides when to use these tools based on the user's query and the conversation context.

## Configuring Tools for a Model

Tools are configured at the model level in the LLM configuration file. 
Each model can have its own set of available tools.

### Configuration File Location

Read the [LLM Configuration](llm-configuration.md) document to find out where the configuration file is located
and how to use it.

### Example Configuration

```json
{
  "models": [
    {
      "hrid": "default-model",
      "model_name": "gpt-4",
      "human_readable_name": "GPT-4 with Tools",
      "provider_name": "default-provider",
      "is_active": true,
      "system_prompt": "You are a helpful assistant.",
      "tools": [
        "web_search_brave",
        "get_current_weather"
      ]
    }
  ],
  "providers": [
    {
      "hrid": "default-provider",
      "base_url": "https://api.openai.com/v1",
      "api_key": "settings.AI_API_KEY",
      "kind": "openai"
    }
  ]
}
```

The `tools` field accepts either:
- A list of tool names: `["tool_name_1", "tool_name_2"]`
- A reference to a settings variable: `"settings.AI_AGENT_TOOLS"`

## Available Tools

To make a tool available to be in a model's configuration, it must be registered in the tool registry located at
`src/backend/chat/tools/__init__.py`.

This is not dynamic - any changes to the tool registry require a code deployment... 
We want to add dynamic loading in the future.

| Tool Name                                | Description                                                   | Documentation                                                               |
|------------------------------------------|---------------------------------------------------------------|-----------------------------------------------------------------------------|
| `get_current_weather`                    | Fake weather tool for testing purposes                        | [Details](tools/get_current_weather.md)                                     |
| `web_search_brave`                       | Web search using Brave Search API with optional summarization | [Details](tools/web_search_brave.md)                                        |
| `web_search_brave_with_document_backend` | Web search using Brave with RAG-based document processing     | [Details](tools/web_search_brave.md#web_search_brave_with_document_backend) |
| `web_search_staan`                       | Web search using the Staan Web Search for AI API              | [Details](tools/web_search_staan.md)                                        |

## Adding a New Tool

To add a new tool to the system, follow these steps:

### 1. Create the Tool Function

Create a new Python file in `src/backend/chat/tools/` with your tool function. The function should:

- Have clear type annotations
- Include a comprehensive docstring (the LLM uses this to understand when to use the tool)
- Accept `RunContext` as the first parameter if it needs access to conversation context
- Return appropriate data types

Example:
```python
"""My custom tool for the chat agent."""

from pydantic_ai import RunContext

def my_custom_tool(ctx: RunContext, param1: str, param2: int) -> dict:
    """
    Brief description of what the tool does.
    
    The LLM uses this description to decide when to call this tool.
    
    Args:
        ctx (RunContext): The run context containing the conversation.
        param1 (str): Description of parameter 1.
        param2 (int): Description of parameter 2.
    
    Returns:
        dict: Description of the return value.
    """
    # Your implementation here
    return {"result": "example"}
```

### 2. Register the Tool

Add your tool to the registry in `src/backend/chat/tools/__init__.py`:

```python
from .my_custom_tool import my_custom_tool

def get_pydantic_tools_by_name(name: str) -> Tool:
    """Get a tool by its name."""
    tool_dict = {
        "get_current_weather": Tool(get_current_weather, takes_ctx=False),
        "web_search_brave": Tool(
            web_search_brave, takes_ctx=False, prepare=only_if_web_search_enabled
        ),
        # Add your tool here
        "my_custom_tool": Tool(
            my_custom_tool, 
            takes_ctx=True,  # Set to True if your tool needs RunContext
            # prepare=only_if_web_search_enabled  # Optional: add conditions
        ),
    }
    return tool_dict[name]
```

### 3. Update Imports

Don't forget to import your tool function at the top of `__init__.py`:

```python
from .my_custom_tool import my_custom_tool
```

### 4. Add to Model Configuration

Add your tool name to the `tools` list in your LLM configuration file or 
to the `AI_AGENT_TOOLS` environment variable for local/test purpose.

## Tool Preparation: Conditional Tool Availability

Some tools should only be available under certain conditions. The `prepare` parameter in the `Tool` constructor 
allows you to specify a function that determines whether a tool should be included.

### The `only_if_web_search_enabled` Prepare Function

This is a built-in prepare function that checks if web search feature is enabled in the conversation context:

```python
async def only_if_web_search_enabled(ctx, tool_def: ToolDefinition) -> ToolDefinition | None:
    """Prepare function to include a tool only if web search is enabled in the context."""
    return tool_def if ctx.deps.web_search_enabled else None
```

### Usage

All web search tools use this prepare function:

```python
"web_search_brave": Tool(
    web_search_brave, 
    takes_ctx=False, 
    prepare=only_if_web_search_enabled
),
```

This ensures that web search tools are only available when the user or conversation settings have enabled web search functionality.

### Creating Custom Prepare Functions

You can create your own prepare functions for custom conditions:

```python
async def only_if_feature_enabled(ctx, tool_def: ToolDefinition) -> ToolDefinition | None:
    """Include tool only if a specific feature is enabled."""
    return tool_def if ctx.deps.feature_enabled else None
```

## Web Search Enable/Disable

Web search tools can be toggled on or off based on conversation settings. When web search is disabled:
- Web search tools are not included in the agent's available tools
- The LLM cannot make web search calls even if it tries
- This is enforced by the `only_if_web_search_enabled` prepare function

The `web_search_enabled` flag is typically set:
- Per conversation in the conversation settings
- Per user preference
- Through admin configuration

## Best Practices

1. **Keep tools focused** - Each tool should do one thing well
2. **Clear documentation** - The LLM relies on docstrings to understand when to use tools
3. **Error handling** - Tools should handle errors gracefully and return meaningful messages
4. **Performance** - Be mindful of API rate limits and timeout values
5. **Security** - Never log sensitive data (API keys, user data, etc.)
6. **Caching** - Use Django's cache framework for expensive operations when appropriate

## Troubleshooting

### Tool Not Being Called

If the LLM isn't calling your tool:
- Check that the tool is registered in `get_pydantic_tools_by_name`
- Verify the tool is in the model's `tools` configuration
- Review the tool's docstring - make it clearer when the tool should be used
- Check if any `prepare` function is preventing the tool from being included

### Tool Errors

If a tool is throwing errors:
- Check the logs for detailed error messages
- Verify all required environment variables are set
- Ensure the tool's dependencies are installed
- Test the tool function independently

We recommend wrapping external API calls in try/except blocks to handle potential issues gracefully and use
the Pydantic AI `ModelRetry` exception to let the LLM manage the errors.

### Tool Response Issues

If the LLM isn't using the tool response correctly:
- Ensure the return type is clear and well-structured
- Consider returning a `ToolReturn` object with metadata
- Check if the response format matches what the LLM expects

## Connectors (MCP)

Everything above describes tools built in this repository. A **connector** is
different: it is one remote MCP server a user has switched on for themselves,
and it *contributes* tools to the assistant rather than being one.

Connectors are declared by the deployment in its connectors file (see
[Declaring a connector](#declaring-a-connector)). A connector reaches the agent
only when all three of these hold:

| Gate | Where |
|------|-------|
| The deployment declares it | the connectors file (`MCP_CONNECTORS_FILE_PATH`; the default declares data.gouv only, and an empty array builds or contacts nothing) |
| The user is in its cohort | the declaration's `feature_flag`, `FEATURE_FLAG_DATAGOUV_CONNECTOR` for data.gouv |
| The user allowed it | data.gouv: `User.allow_datagouv_connector` (off by default); other connectors have no opt-in yet (#985). **Or** the user forced the connector for that turn |

`UserConnector` in `chat/connectors/turn.py` holds all three, for any connector;
`chat/connectors/registry.py` builds one per declaration, with
`allow_datagouv_connector` as data.gouv's opt-in. The first two are
turn-independent and answered once per request as `enabled`; adding the third
gives `available`: a connector the user has actually consented to. The third
depends on the turn, because forcing stands in for the opt-in — which is why
`toolsets()` asks for `available or forced` rather than `available` alone. A force never satisfies the first two: it is consent,
not configuration, and one the gates deny is logged and dropped.

A turn holds every connector at once, in a `TurnConnectors` (same module),
built by `turn_connectors()` in `chat/connectors/registry.py` from the
declarations, so the agent, the stream and the analytics never name a
connector. Forces and outages are per slug: a force on a slug the turn does not
hold is logged (`connector_forced_but_undeclared`) and dropped, and each
connector that goes down owes its own notice. Two slugs whose tool prefixes
overlap (`data` and `data_gouv` both claim `data_gouv_search`) are refused: the
first declared is kept and the later one is refused like any bad declaration,
so a tool call can never reach the wrong server. `TurnConnectors` checks it
again and raises.

What the connector *is* lives apart from that per-turn state, in a
`ConnectorDefinition` (`chat/connectors/definition.py`): an immutable,
keyword-only value holding its slug, name, URL, `tier`, instructions for the
model, timeouts and feature flag. `ConnectorDefinition.from_dict` builds it
from one declaration, and `UserConnector` reads its endpoint, timeouts, cohort
and wordings from it. A definition is validated when built: the `tier`
(`internal`, `partner` or `untrusted`, for how far the connector's operator is
trusted) is required, and bad slugs, malformed URLs and negative or
non-finite timeouts are refused — `0` means no limit. The forced and
unreachable wordings the model sees are derived from the connector's `name`.

Two fields of a declaration bound how long a connector may hold a turn.
`init_timeout` (default `5.0` seconds) bounds the whole
connection: `enter_mcp_toolsets` is handed that budget and holds it itself rather
than leaving it to the MCP client, whose own `init_timeout` covers the protocol handshake but
not the transport connect underneath it. `read_timeout`
(default `30.0` seconds) then bounds each individual tool call, because a server
can complete the handshake and still stall on the call itself — the library's
own default there is five minutes. A call that times out reaches the model as a
failed tool result, so the model answers without it.

Setting either to `0` disables that bound, the way `0` and `None` mean "no
limit" elsewhere in Django and in the HTTP stack underneath.

Its tools reach the model under the connector's prefix, so the server's
`search_datasets` is offered to the agent as `datagouv_search_datasets`.

The server's tool descriptions say how to use each tool, never when. So the
connector's toolset carries our own instruction on when to reach for them:
official French public data, or a request for a dataset, a file or an API. It is
supplied through the toolset's `get_instructions`, so it reaches the model
exactly when the tools do. The wording belongs to
`UserConnector.instruction()`, never to the server (see
`include_instructions=False` below).

The connector's toolsets are attached per turn, inside `_run_agent`'s
`AsyncExitStack`. A connector that cannot be reached is logged and dropped for
that turn: the user still gets an answer, built without it. A third-party
service being down must never cost someone their turn.

What the user is told about that depends on whether they asked for it. A
connector the assistant merely *may* consult stays silent. A connector the user
**forced** and that we could not reach still produces an answer, but the model
is instructed to say what it could not consult, and the turn streams a
`connector_unavailable` notice the frontend raises as a toast. The event type is
mirrored as a constant on both sides (`CONNECTOR_UNAVAILABLE_EVENT_TYPE`, in
`chat/clients/pydantic_ai.py` and `useChat.tsx`); changing one without the other
silently drops the notice.

A connector the gates deny is not an outage: nothing was contacted, so forcing
one reports nothing at all.

Neither is every failed tool call. A server that answers the handshake and then
goes away mid-turn owes the same notice as one that never answered, but a tool
that simply replies with an error, or a call the model got the arguments wrong
for, does not — the server was reached. Both reach the stream as the same
retryable tool error, so the two are told apart at the tool-call boundary
instead: `ConnectorToolset` (`chat/connectors/runtime.py`) wraps the connector's
toolset and reports only the failures that never got an answer
(`is_connector_unreachable`, `chat/connectors/errors.py`). Argument
validation fails before the call reaches that wrapper, so it cannot be mistaken
for an outage.

Every outage, whether a read timeout, a protocol error or a transport error the
MCP client passes through, is handed to the model as a failed tool result rather
than a retry: another attempt would wait out the same timeout, and running out of
retries would cost the user their turn. The turn continues, the notice is
streamed alongside that result, and the connector is not called again for the
rest of the turn.

### Declaring a connector

A deployment declares its connectors in a JSON file, whose path
`MCP_CONNECTORS_FILE_PATH` names, as `LLM_CONFIGURATION_FILE_PATH` does for the
models. The file holds an array, one object per connector. The default,
`conversations/configuration/mcp/default.json`, declares data.gouv, offered
only to its cohort:

```json
[
  {
    "slug": "datagouv",
    "name": "data.gouv.fr",
    "description": {
      "default": "Let the Assistant search French public open data published on data.gouv.fr.",
      "fr": "Autoriser l'Assistant à rechercher dans les données publiques françaises publiées sur data.gouv.fr.",
      "nl": "Laat de Assistant zoeken naar Franse openbare gegevens die zijn gepubliceerd op data.gouv.fr."
    },
    "icon": [
      "data:image/svg+xml;base64,PHN2ZyB3aWR0aD0iMTYiIGhlaWdodD0iMTYiIHZpZXdCb3g9IjAgMCAxNiAxNiIgZmlsbD0ibm",
      "…"
    ],
    "url": "https://mcp.data.gouv.fr/mcp",
    "tier": "partner",
    "feature_flag": "datagouv_connector",
    "instructions": "The data.gouv.fr tools search France's open-data catalogue: datasets, the organisations that publish them, and public APIs. Use them when the answer depends on official French public data (statistics, registries, local facilities, prices, figures for a commune or département), or when the user asks for a dataset, a file or an API. Prefer them over answering such figures from memory. Do not use them for questions about other countries, general knowledge, administrative procedures, writing or coding tasks, or questions about the user's attached documents."
  }
]
```

The `icon` is cut short here: the file gives the whole data URI.

| Field | Required | Meaning |
|-------|----------|---------|
| `slug` | yes | `^[a-z][a-z0-9_]{0,19}$`. Prefixes tool names and keys opt-ins and analytics: never change it |
| `name` | yes | Shown to the user and the model |
| `url` | yes | Streamable-HTTP endpoint, `http` or `https` |
| `tier` | yes | `internal`, `partner` or `untrusted`. Recorded, not enforced yet |
| `instructions` | yes | When the model should use the tools, in English. Never taken from the server |
| `init_timeout` | no | Seconds to connect, default `5.0`, `0` for no limit |
| `read_timeout` | no | Seconds per tool call, default `30.0`, `0` for no limit |
| `feature_flag` | no | A `FEATURE_FLAGS` field gating the connector; absent for everyone |
| `description` | no | Shown in Settings: a `default` text, and one per two-letter language code (`fr`, not `fr-fr`), `{"default": "…", "fr": "…"}`. A language without its own text gets the `default` one, as in the theme footer |
| `icon` | no | A base64 data URI, `data:image/svg+xml;base64,…` (or `png`, `jpeg`, `gif`, `webp`), as for a model's icon in the LLM configuration. A long URI may be split into a list of strings, joined as they are |

Write `instructions` in English, like the rest of the system prompt they join.
They are one string, sent to the model whatever the user's language. Only
`description`, shown to the user, is given per language.

Only the shape of an `icon` is kept, filled with the text colour so it follows
the light and dark themes. Use a transparent background, or it shows as a solid
square, and a shape that reads in one colour at 16 px.

An invalid declaration is refused whole, logged as
`connector_declaration_refused`, and left out; the others keep working. When
two slugs are equal or their tool prefixes overlap, the first one wins.

The file is read again on every turn, so an edited file applies without a
restart. With the Helm chart, set `backend.mcpConnectors.enabled` and put the
array in `backend.mcpConnectors.file_content`: the chart mounts it in place of
the default, in the backend, the Celery workers and the jobs. Keep one file per
environment, as for the LLM configuration, and read it from the values:

```yaml
backend:
  mcpConnectors:
    enabled: true
    file_content: {{ readFile "./configuration/mcp/<environment>.json" }}
```

`src/helm/env.d/common/configuration/mcp/demo.json` is an example of such a
file, every field written out.

So that a bad declaration never ships unnoticed, `manage.py check` reports each
one as a `chat.E101` error: a file that cannot be read, invalid JSON, anything
but an array, an unknown or missing field (`tier` included), a bad or duplicate slug, overlapping prefixes,
an unknown feature flag, or any value the definition refuses. The Helm migrate
job runs the check before migrating, so the deployment fails and its log says
why.

#### Upgrading from `DATAGOUV_CONNECTOR_*`

These settings are no longer read. Declare data.gouv in the connectors file as
above, **keeping the `datagouv` slug** so opt-ins, forcing and analytics still
apply. The default file already does, so a deployment that mounts no file of its
own keeps data.gouv for its cohort.

### Listing connectors

`GET /connector-configuration/` lists to a signed-in user the connectors they
may use (slug, name, description, icon, frontend flag name), never their URL. A
connector behind a `feature_flag` the user does not have is left out.

### Forcing a connector

`POST /chats/{id}/conversation/` takes a `force_datagouv` query parameter (boolean,
default `false`), alongside the existing `force_web_search`. It applies to that
turn only, and stands in for `User.allow_datagouv_connector`. The view turns it
into a list of slugs (`["datagouv"]`), which is all the agent knows; #985 makes
the request itself carry the list.

The request is per turn; the UI control is not reset by sending. A force the
user switches on stays on until they switch it off, surviving a reload, as
`force_web_search` already does. Every message sent meanwhile carries it.

A force the gates deny — the deployment does not declare the connector, or
the user is outside its cohort — contacts nothing, so the user is told nothing
and no `connector_forced` event is recorded. It is logged instead: the chat
button is shown on the cohort flag alone, so a deployment that sets the flag
without declaring data.gouv has no other symptom. A force on a slug the turn
does not hold is dropped too, and logged as `connector_forced_but_undeclared`,
so a slug the client got wrong is not invisible.

Two PostHog events measure the connector: `connector_toggled` (`connector_id`,
`enabled`) when a user changes the Settings opt-in, and `connector_forced`
(`connector_id`, `reachable`) once per forced turn, whose `reachable` property
is the connector's outage rate. It is deliberately not called `available`: that
word means the standing state of the connector for a user, not whether this turn
got through.

### Trust boundary

A connector is a remote MCP server, so the server — not this repository —
authors the tool names, descriptions and results that enter the model's
context. For data.gouv, a state-run service, we accept all three as-is: a
connector is trusted about as much as a web page the assistant reads.

We do not accept the server's own initialization instructions.
`include_instructions=False` is set explicitly rather than left to the library
default, so a connector can never append to the agent's instructions.

We considered an allowlist of reviewed tool names and rejected it: it silently
freezes a connector's capabilities and depends on a maintainer noticing when
the server publishes new ones.

This boundary was set for a government-run server and is the precedent for
every connector that follows. Reconsider it before shipping a connector this
team does not operate or trust.

## See Also

- [Web Search Configuration](llm-configuration.md)
- [Slide Deck Generation](presentations.md)
- [Architecture](architecture.md)
- [Environment Variables](env.md)

