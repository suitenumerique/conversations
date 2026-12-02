"""MCP connectors: remote servers whose tools the agent may use for a user.

- `definition`: what a connector is, as an immutable, validated value.
- `turn`: a connector's state for one user and one turn.
- `datagouv`: the data.gouv.fr connector, from its settings.
- `errors`: how an unreachable server shows itself.
- `runtime`: the toolset the agent sees, and how it is entered.
"""
