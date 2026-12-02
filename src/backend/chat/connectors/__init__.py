"""MCP connectors: remote servers whose tools the agent may use for a user.

- `definition`: what a connector is, as an immutable, validated value.
- `datagouv`: the data.gouv.fr connector's definition, from its settings.
- `errors`: how an unreachable server shows itself.
- `runtime`: the toolset the agent sees, and how it is entered.

The data.gouv connector's per-turn state still lives in `chat.mcp_servers`.
"""
