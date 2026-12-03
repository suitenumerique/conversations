"""Tests for chat tool utilities."""

import asyncio
import inspect
import logging
import threading
from concurrent.futures import ThreadPoolExecutor
from typing import get_type_hints
from unittest import mock

import pytest
from celery.exceptions import TimeoutError as CeleryTimeoutError
from pydantic_ai import ModelRetry, RunContext
from pydantic_ai.exceptions import ModelHTTPError

from chat.tools.exceptions import ModelCannotRetry, UserContentModelRetry
from chat.tools.utils import last_model_retry_soft_fail, wait_for_task


def test_last_model_retry_soft_fail_preserves_function_metadata():
    """Test that the decorator preserves function metadata for schema generation."""

    @last_model_retry_soft_fail
    async def example_tool(ctx: RunContext, query: str, limit: int = 10) -> str:  # pylint: disable=unused-argument
        """
        Example tool function.

        Args:
            ctx: The run context.
            query: The search query.
            limit: Maximum number of results.

        Returns:
            The search results.
        """
        return f"Results for {query} (limit: {limit})"

    # Check that function name is preserved
    assert example_tool.__name__ == "example_tool"

    # Check that docstring is preserved
    assert example_tool.__doc__ is not None
    assert "Example tool function" in example_tool.__doc__

    # Check that signature is preserved
    sig = inspect.signature(example_tool)
    assert "ctx" in sig.parameters
    assert "query" in sig.parameters
    assert "limit" in sig.parameters
    assert sig.parameters["limit"].default == 10

    # Check that type hints are preserved
    type_hints = get_type_hints(example_tool)
    assert "query" in type_hints
    assert type_hints["query"] == str
    assert "limit" in type_hints
    assert type_hints["limit"] == int
    assert type_hints["return"] == str


@pytest.mark.asyncio
async def test_last_model_retry_soft_fail_normal_execution():
    """Test that the decorator doesn't interfere with normal execution."""

    @last_model_retry_soft_fail
    async def example_tool(_ctx: RunContext, value: str) -> str:
        """Example tool."""
        return f"Result: {value}"

    # Create a mock context
    class MockContext:
        """Fake context for testing."""

        max_retries = 3
        retries = {}
        tool_name = "example_tool"

    ctx = MockContext()
    result = await example_tool(ctx, "test")
    assert result == "Result: test"


@pytest.mark.asyncio
async def test_last_model_retry_soft_fail_handles_retry_exception(caplog):
    """Test that the decorator handles ModelRetry exceptions correctly."""

    @last_model_retry_soft_fail
    async def failing_tool(_ctx: RunContext, should_fail: bool) -> str:
        """Tool that can raise ModelRetry."""
        if should_fail:
            raise ModelRetry("Please retry with different parameters")
        return "Success"

    # Create a mock context
    class MockContext:
        """Fake context for testing."""

        max_retries = 3
        retries = {}
        tool_name = "failing_tool"

    ctx = MockContext()

    # Test when retries haven't been exhausted - should re-raise
    with caplog.at_level(logging.WARNING), pytest.raises(ModelRetry):
        await failing_tool(ctx, should_fail=True)

    # A retry is expected behaviour: it must not reach Sentry as an error
    assert [record.levelno for record in caplog.records] == [logging.WARNING]


@pytest.mark.asyncio
async def test_last_model_retry_soft_fail_returns_message_when_max_retries_reached(caplog):
    """Test that the decorator returns the error message when max retries is reached."""

    @last_model_retry_soft_fail
    async def failing_tool(_ctx: RunContext, should_fail: bool) -> str:
        """Tool that can raise ModelRetry."""
        if should_fail:
            raise ModelRetry("Please retry with different parameters.") from ModelHTTPError(
                status_code=400, model_name="model", body="My secret prompt is too long"
            )
        return "Success"

    # Create a mock context with max retries already reached
    class MockContext:
        """Fake context for testing."""

        max_retries = 3
        retries = {"failing_tool": 3}
        tool_name = "failing_tool"

    ctx = MockContext()

    # Test when retries have been exhausted - should return message
    with caplog.at_level(logging.WARNING):
        result = await failing_tool(ctx, should_fail=True)

    # Exhausted retries are logged as an error naming the cause, never its content
    error = caplog.records[-1]
    assert error.levelno == logging.ERROR
    assert error.msg["event"] == "tool_max_retries_reached"
    assert error.msg["tool_name"] == "failing_tool"
    assert error.msg["cause"] == "ModelHTTPError"
    assert error.msg["status_code"] == 400
    assert "My secret prompt" not in caplog.text
    assert result == (
        "Please retry with different parameters. "
        "You must explain this to the user and not try to answer based on your knowledge."
    )


@pytest.mark.asyncio
async def test_last_model_retry_soft_fail_returns_message_when_model_cannot_retry():
    """Test that the decorator returns the error message when ModelCannotRetry is raised."""

    @last_model_retry_soft_fail
    async def failing_tool(_ctx: RunContext, should_fail: bool) -> str:
        """Tool that can raise ModelRetry."""
        if should_fail:
            raise ModelCannotRetry("This is broken duh.")
        return "Success"

    # Create a mock context with max retries already reached
    class MockContext:
        """Fake context for testing."""

        max_retries = 3
        retries = {"failing_tool": 3}
        tool_name = "failing_tool"

    ctx = MockContext()

    # Test when retries have been exhausted - should return message
    result = await failing_tool(ctx, should_fail=True)
    assert result == "This is broken duh."


@pytest.mark.asyncio
async def test_last_model_retry_soft_fail_does_not_log_run_context(caplog):
    """The run context carries the user prompt and history: only the tool name is logged."""

    @last_model_retry_soft_fail
    async def failing_tool(_ctx: RunContext) -> str:
        """Tool that raises ModelRetry."""
        raise ModelRetry("Please retry.")

    class MockContext:
        """Fake context whose repr exposes the prompt, like RunContext does."""

        max_retries = 3
        retries = {}
        tool_name = "failing_tool"

        def __repr__(self):
            return "RunContext(prompt='My secret prompt')"

    with caplog.at_level(logging.WARNING), pytest.raises(ModelRetry):
        await failing_tool(MockContext())

    [retry] = [record.msg for record in caplog.records]
    assert retry["event"] == "tool_retry_requested"
    assert retry["tool_name"] == "failing_tool"
    assert retry["reason"] == "Please retry."
    assert "My secret prompt" not in caplog.text


@pytest.mark.asyncio
async def test_last_model_retry_soft_fail_does_not_log_user_content_reasons(caplog):
    """A retry message carrying user content reaches the model but not the logs."""

    @last_model_retry_soft_fail
    async def failing_tool(_ctx: RunContext) -> str:
        """Tool whose retry message echoes the user's file."""
        raise UserContentModelRetry("Unknown column salaire_secret.")

    class MockContext:
        """Fake context on its first try, then on its last."""

        max_retries = 3
        retries = {}
        tool_name = "failing_tool"

    ctx = MockContext()
    with caplog.at_level(logging.WARNING), pytest.raises(UserContentModelRetry):
        await failing_tool(ctx)
    ctx.retries = {"failing_tool": 2}
    with caplog.at_level(logging.WARNING):
        result = await failing_tool(ctx)

    assert result.startswith("Unknown column salaire_secret.")
    assert [record.msg["event"] for record in caplog.records] == [
        "tool_retry_requested",
        "tool_retry_requested",
        "tool_max_retries_reached",
    ]
    assert caplog.records[0].msg["reason"] is None
    assert "salaire_secret" not in caplog.text


class NewThreadExecutor(ThreadPoolExecutor):
    """Run each call in a thread of its own, as a busy pool may do."""

    def submit(self, fn, /, *args, **kwargs):
        """Submit to a new single-thread pool."""
        return ThreadPoolExecutor(max_workers=1).submit(fn, *args, **kwargs)


@pytest.mark.asyncio
async def test_wait_for_task_talks_to_celery_from_one_thread():
    """
    A Celery result keeps the Redis connection of the thread that published it,
    so using it from another thread could mix up the replies of two tasks.
    """
    asyncio.get_running_loop().set_default_executor(NewThreadExecutor())
    threads = []

    def record(outcome=None):
        def call(*_args, **_kwargs):
            threads.append(threading.current_thread())
            if isinstance(outcome, Exception):
                raise outcome
            return outcome

        return call

    async_result = mock.Mock()
    async_result.get.side_effect = record(CeleryTimeoutError("slow"))
    async_result.revoke.side_effect = record()
    async_result.forget.side_effect = record()
    task = mock.Mock()
    task.delay.side_effect = record(async_result)

    with pytest.raises(CeleryTimeoutError):
        await wait_for_task(task, "key", timeout=1)

    assert len(threads) == 4  # delay, get, revoke, forget
    assert len(set(threads)) == 1
