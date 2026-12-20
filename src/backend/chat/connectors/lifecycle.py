"""Retiring a connector: its slug leaves every user's opt-ins.

Opt-ins hold slugs, with no key to the declarations, so a removed connector
leaves them behind. Declaring it `retired` stops it at once; `retire_connectors`
then removes the slug from the users.
"""

from django.db.models import F, Func, JSONField, TextField, Value
from django.db.models.functions import Cast
from django.dispatch import Signal

import structlog

from core.models import User

from chat.connectors.registry import retired_slugs

logger = structlog.get_logger("chat.mcp_servers")

# Sent once per retired slug, on every run, after its opt-ins are removed.
# Per-user state a connector's authentication may keep later (say, a cached
# Menshen token) is dropped by a receiver; it must be safe to run again.
connector_retired = Signal()


class _Without(Func):  # pylint: disable=abstract-method
    """`jsonb - text`: the array without that string."""

    arg_joiner = " - "
    template = "%(expressions)s"
    output_field = JSONField()


def _remove_slug(slug: str) -> int:
    """Remove `slug` from every user's opt-ins in one statement; the users changed."""
    return User.objects.filter(allowed_connectors__contains=[slug]).update(
        allowed_connectors=_Without(F("allowed_connectors"), Cast(Value(slug), TextField()))
    )


def retire_connectors() -> dict[str, int]:
    """Remove every retired slug from users' opt-ins; how many users lost each.

    Safe to rerun: a second run changes nothing.
    """
    removed = {}
    for slug in retired_slugs():
        removed[slug] = _remove_slug(slug)
        logger.info("connector_retired", connector_id=slug, users=removed[slug])
        connector_retired.send(sender=None, slug=slug)
    return removed
