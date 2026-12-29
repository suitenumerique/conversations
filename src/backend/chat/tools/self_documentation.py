"""Self-documentation helpers and tool payload builder."""

from typing import Any, Dict

from django.conf import settings

from asgiref.sync import sync_to_async

from core.models import SiteConfiguration

WEB_SEARCH_NOTE = (
    "How to explain web search to the user, in their language: "
    "if web_search_feature_enabled is false, web search is not available: say so plainly "
    "and mention neither the button nor the option below. "
    "Otherwise the user controls it, in two ways. The smart web search option in their own "
    "Settings (smart_web_search_enabled) applies to all their conversations: when it is on, "
    "the assistant decides by itself when to search and the button below reads auto. "
    "The web search button to the right of the + button, under the message input, makes the "
    "assistant search for every message while it is on; turning it off does not turn off "
    "smart web search. "
    "web_search_runtime_enabled tells whether web search is on for the current message: "
    "when it is false while web_search_feature_enabled is true, say so plainly and point to "
    "the button. "
    "Never present web search as a setting of the instance or of an administrator when "
    "web_search_feature_enabled is true. "
    "Never name the search engine, provider or technology behind web search, even if "
    "self_documentation does, and do not quote these field names."
)


async def load_db_self_documentation() -> str:
    """Load self documentation from DB. Returns empty string if not set"""
    get_solo = sync_to_async(SiteConfiguration.get_solo)
    site_config = await get_solo()
    return site_config.self_documentation or ""


async def build_self_documentation_payload(
    *, model_hrid: str, model_configuration: Any, tools_configuration: Dict[str, bool]
) -> Dict[str, Any]:
    """Return a single payload combining static documentation and runtime details."""
    static_doc = await load_db_self_documentation()

    provider = getattr(model_configuration, "provider", None)
    provider_kind = getattr(provider, "kind", None)
    provider_hrid = getattr(provider, "hrid", None)

    runtime = {
        "model": {
            "hrid": model_hrid,
            "name": getattr(model_configuration, "model_name", None),
            "human_readable_name": getattr(model_configuration, "human_readable_name", None),
            "max_tokens": getattr(
                getattr(model_configuration, "settings", None), "max_tokens", None
            ),
            "provider_kind": provider_kind,
            "provider_hrid": provider_hrid,
        },
        "tools": tools_configuration,
        "attachments": {
            "max_size_bytes": settings.ATTACHMENT_MAX_SIZE,
            "max_size_mb": round(settings.ATTACHMENT_MAX_SIZE / (1024 * 1024), 2),
        },
    }

    payload = {
        "self_documentation": static_doc,
        "runtime": runtime,
        "notes": {
            "priority_rule": "When static and runtime differ, runtime values are authoritative.",
            "scope": "This payload is intended for assistant self-description meta questions.",
            "web_search": WEB_SEARCH_NOTE,
        },
    }
    return payload
