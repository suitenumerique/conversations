"""Tests for the per-user Docs request bucket."""

import pytest
from freezegun import freeze_time

from chat.docs_subpages.throttle import DocsRequestBucket

pytestmark = pytest.mark.usefixtures("clear_cache")


def test_bucket_grants_per_minute_then_waits_per_user():
    """40 requests pass in a minute, the 41st waits for the next minute; users are apart."""
    with freeze_time("2026-12-09T10:00:15Z"):
        bucket = DocsRequestBucket(user_id="alice", per_minute=40)
        assert [bucket.take() for _ in range(40)] == [0.0] * 40
        assert bucket.take() == 45.0
        assert DocsRequestBucket(user_id="bob", per_minute=40).take() == 0.0

    with freeze_time("2026-12-09T10:01:00Z"):
        assert bucket.take() == 0.0


@pytest.mark.asyncio
async def test_bucket_wait_sleeps_until_granted(monkeypatch):
    """``wait`` sleeps for the time ``take`` asks, then returns once a token is granted."""
    slept = []
    with freeze_time("2026-12-09T10:00:50Z") as frozen:

        async def fake_sleep(seconds):
            slept.append(seconds)
            frozen.tick(seconds)

        monkeypatch.setattr("chat.docs_subpages.throttle.asyncio.sleep", fake_sleep)
        bucket = DocsRequestBucket(user_id="alice", per_minute=1)
        await bucket.wait()
        await bucket.wait()

    assert slept == [10.0]
