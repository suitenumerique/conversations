"""What the eval asks Albert outside the agent's runs."""

from urllib.parse import urljoin

from django.conf import settings

import httpx


class EvalCollectionMissingError(RuntimeError):
    """The eval collection no longer exists in Albert."""


def fetch_model_ids() -> list[str]:
    """Ids of the models Albert serves, to detect embedding model changes between runs."""
    response = httpx.get(
        urljoin(settings.ALBERT_API_URL, "/v1/models"),
        headers={"Authorization": f"Bearer {settings.ALBERT_API_KEY}"},
        timeout=settings.ALBERT_API_TIMEOUT,
    )
    response.raise_for_status()
    return sorted(model["id"] for model in response.json()["data"])
