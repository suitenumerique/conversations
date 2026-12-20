"""MCP connectors: remote servers whose tools the agent may use for a user.

- `definition`: what a connector is, as an immutable, validated value.
- `turn`: one user's connectors for one turn (`UserConnector`, `TurnConnectors`).
- `registry`: the connectors declared in the connectors file, for one user's turn.
- `errors`: how an unreachable server shows itself.
- `runtime`: the toolset the agent sees, and how it is entered.
"""
