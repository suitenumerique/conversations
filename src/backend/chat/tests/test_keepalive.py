"""Tests for the async chat stream's keepalive wrapper."""

import asyncio

import pytest

from chat.keepalive import stream_with_keepalive_async
from chat.vercel_ai_sdk.encoder.encoder import DONE_FRAME


@pytest.mark.asyncio
async def test_keepalive_drains_frames_queued_at_the_timeout(monkeypatch):
    final_frames = ["last text", "finish", DONE_FRAME]
    producer_finished = asyncio.Event()

    async def source():
        for frame in final_frames:
            yield frame
        producer_finished.set()

    wait_for = asyncio.wait_for

    async def first_wait(awaitable, timeout):
        del timeout
        monkeypatch.setattr(asyncio, "wait_for", wait_for)
        await producer_finished.wait()
        awaitable.close()
        raise TimeoutError

    monkeypatch.setattr(asyncio, "wait_for", first_wait)
    assert [frame async for frame in stream_with_keepalive_async(source())] == final_frames


@pytest.mark.asyncio
async def test_keepalive_propagates_a_timeout_from_its_source():
    async def source():
        yield "initial text"
        raise TimeoutError("source timed out")

    stream = stream_with_keepalive_async(source())
    assert await anext(stream) == "initial text"
    with pytest.raises(TimeoutError, match="source timed out"):
        await anext(stream)
