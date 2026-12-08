"""`MCP_CONNECTORS` declarations for tests, written as a deployment would."""

from chat.connectors.datagouv import DATAGOUV_SLUG

DATAGOUV_URL = "https://mcp.data.gouv.fr/mcp"

# The instruction data.gouv had when it was hard-coded; deployments copy it
# into their declaration (docs/tools.md).
DATAGOUV_INSTRUCTIONS = (
    "The data.gouv.fr tools search France's open-data catalogue: datasets, "
    "the organisations that publish them, and public APIs. Use them when the "
    "answer depends on official French public data (statistics, registries, "
    "local facilities, prices, figures for a commune or département), or "
    "when the user asks for a dataset, a file or an API. Prefer them over "
    "answering such figures from memory. Do not use them for questions about "
    "other countries, general knowledge, administrative procedures, "
    "writing or coding tasks, or "
    "questions about the user's attached documents."
)


def datagouv_declaration(**overrides) -> dict:
    """data.gouv as declared before #1010, with any field overridden."""
    return {
        "slug": DATAGOUV_SLUG,
        "name": "data.gouv.fr",
        "url": DATAGOUV_URL,
        "tier": "partner",
        "instructions": DATAGOUV_INSTRUCTIONS,
        "feature_flag": "datagouv_connector",
        **overrides,
    }


def declare_datagouv(settings, url=DATAGOUV_URL, **overrides) -> None:
    """Declare data.gouv, alone, in `settings.MCP_CONNECTORS`; no URL declares nothing."""
    settings.MCP_CONNECTORS = [datagouv_declaration(url=url, **overrides)] if url else []
