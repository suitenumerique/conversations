"""Per-user budget of Docs API requests, shared by every sub-pages call.

Docs throttles each user at 80 requests per minute, shared with their own Docs
tab. Conversations spends at most ``docs_requests_per_minute`` of them (default
40) on sub-pages: imports, turn detection and the children proxy all draw from
the same per-user budget.
"""

import asyncio
import time

from django.core.cache import cache

from asgiref.sync import sync_to_async

_WINDOW_SECONDS = 60


class DocsRequestBucket:
    """A per-user, per-minute budget of Docs requests, counted in the cache.

    The count lives in one cache key per user and minute, seeded with ``add``
    and bumped with ``incr``: both are atomic on Redis, so concurrent workers
    and requests never overspend. Windows are aligned on the epoch so every
    process agrees on the current one.
    """

    def __init__(self, user_id, per_minute: int):
        self.user_id = user_id
        self.per_minute = per_minute

    def take(self) -> float:
        """Spend one request: 0.0 when granted, else the seconds until the next window."""
        now = time.time()
        key = f"docs_requests:{self.user_id}:{int(now) // _WINDOW_SECONDS}"
        # The key outlives its window, so ``incr`` never races its expiry.
        if cache.add(key, 1, timeout=2 * _WINDOW_SECONDS):
            count = 1
        else:
            try:
                count = cache.incr(key)
            except ValueError:
                # Evicted between the two calls: count this request alone.
                count = 1
        if count <= self.per_minute:
            return 0.0
        return _WINDOW_SECONDS - (now % _WINDOW_SECONDS)

    async def wait(self) -> None:
        """Sleep until a request is granted, then spend it."""
        while delay := await sync_to_async(self.take)():
            await asyncio.sleep(delay)
