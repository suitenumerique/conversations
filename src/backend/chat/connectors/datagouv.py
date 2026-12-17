"""The data.gouv.fr connector's slug.

data.gouv is declared in the connectors file like any other connector (see
`chat.connectors.registry`). Only its slug is known to the code, because the
user's opt-in (`allow_datagouv_connector`), the chat box's force button and the
frontend still name it until consent covers every connector (#985).
"""

# The connector's name in code, events and tool names, never shown to a user.
# Mirrored by the frontend, which reads it off the notice. Must not change:
# existing opt-ins, tool names and analytics are keyed on it.
DATAGOUV_SLUG = "datagouv"
