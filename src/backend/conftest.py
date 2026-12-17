"""Global fixtures for the backend tests."""

import io
import json
import logging

from django.conf import settings as django_settings

import freezegun
import posthog
import pytest
import sentry_sdk
from freezegun.api import FakeDate, FakeDatetime
from httpcore._backends.anyio import AnyIOBackend
from httpcore._backends.sync import SyncBackend
from httpcore2._backends.anyio import AnyIOBackend as AnyIOBackend2
from httpcore2._backends.sync import SyncBackend as SyncBackend2
from pydantic_core import core_schema
from rest_framework.test import APIClient
from sentry_sdk.transport import Transport
from urllib3.connectionpool import HTTPConnectionPool

from conversations.observability_settings import (
    ObservabilitySettings,
    scrub_sentry_breadcrumb,
    scrub_sentry_event,
)

# freeze_time() scans every loaded module's attributes via getattr(), which
# triggers langfuse.api's lazy __getattr__-based submodule imports. If that
# first-time import of a langfuse pydantic model happens while datetime is
# already patched, schema generation for its datetime field breaks
# permanently for the rest of the worker process. Skip scanning langfuse.
freezegun.configure(extend_ignore_list=["langfuse"])
# Since pydantic 2.14, a schema built while time is frozen sees freezegun's
# FakeDatetime/FakeDate (the patched module attributes) and no longer maps
# them to the datetime/date schemas (pydantic/pydantic#14055, won't fix).
# Lazily built schemas (pydantic_ai's message adapters, ...) then fail inside
# frozen tests. Give the fakes their schemas explicitly.
FakeDatetime.__get_pydantic_core_schema__ = classmethod(
    lambda cls, source, handler: core_schema.datetime_schema()
)
FakeDate.__get_pydantic_core_schema__ = classmethod(
    lambda cls, source, handler: core_schema.date_schema()
)


@pytest.fixture(name="json_logs")
def json_logs_fixture():
    """Render root logger records with the production JSON formatter; yield the parsed lines."""
    config = dict(ObservabilitySettings.LOGGING["formatters"]["json"])
    formatter_class = config.pop("()")
    stream = io.StringIO()
    handler = logging.StreamHandler(stream)
    handler.setFormatter(formatter_class(**config))
    root = logging.getLogger()
    root.addHandler(handler)

    def parsed_lines():
        return [json.loads(line) for line in stream.getvalue().splitlines()]

    yield parsed_lines
    root.removeHandler(handler)


class CaptureTransport(Transport):
    """Keep the events Sentry would send, instead of sending them."""

    def __init__(self, options=None):
        super().__init__(options)
        self.events = []

    def capture_envelope(self, envelope):
        self.events.extend(item.payload.json for item in envelope.items if item.type == "event")


@pytest.fixture(name="sentry_events")
def sentry_events_fixture():
    """A Sentry client configured like production's hooks; yield what it captures."""
    transport = CaptureTransport()
    # Drop the tags and breadcrumbs earlier tests left on the shared scopes
    sentry_sdk.get_isolation_scope().clear()
    sentry_sdk.get_current_scope().clear()
    sentry_sdk.init(
        dsn="https://key@sentry.invalid/1",
        transport=transport,
        before_send=scrub_sentry_event,
        before_breadcrumb=scrub_sentry_breadcrumb,
        # Their patches outlive the client, even an inactive one: pydantic-ai's
        # adds a capability to every agent the later tests build
        auto_enabling_integrations=False,
    )
    yield transport.events
    # empty, not None: SENTRY_DSN is not read back
    sentry_sdk.init(dsn="", auto_enabling_integrations=False)


@pytest.fixture
def api_client():
    """Fixture to provide an API client for testing."""
    return APIClient()


@pytest.fixture(autouse=True, scope="session")
def no_connectors_by_default(tmp_path_factory):
    """Declare no connector, so no test depends on the tracked default file.

    Set once on the settings, not through the `settings` fixture: pytest-django
    sets `monkeypatch` up first, so a per-test override would be torn down
    before it, and a test monkeypatching a setting Django lacks would then fail
    to delete it. `settings` and `declare_connectors` still override it.
    """
    path = tmp_path_factory.mktemp("mcp") / "empty.json"
    path.write_text("[]", encoding="utf-8")
    django_settings.MCP_CONNECTORS_FILE_PATH = str(path)


@pytest.fixture(name="declare_connectors")
def declare_connectors_fixture(settings, tmp_path):
    """Write a connectors file and point `MCP_CONNECTORS_FILE_PATH` at it; return its path.

    A list is written as JSON, a string as is (to write a broken file).
    """

    def _declare(declarations) -> str:
        path = tmp_path / "mcp_connectors.json"
        content = declarations if isinstance(declarations, str) else json.dumps(declarations)
        path.write_text(content, encoding="utf-8")
        settings.MCP_CONNECTORS_FILE_PATH = str(path)
        return str(path)

    return _declare


@pytest.fixture(autouse=True)
def no_http_requests(monkeypatch):
    """
    Prevents HTTP requests from being made during tests.
    This is useful for tests that do not require actual HTTP requests
    and helps to avoid network-related issues.

    Both transports are covered: urllib3, used by `requests` (still pulled in by
    third-party libraries such as mozilla-django-oidc, posthog and the OTLP
    exporter), httpcore, used by `httpx` for our own outbound calls, and
    httpcore2, used by `httpx2` for the clients pydantic-ai creates (LLM calls).

    The httpcore/httpcore2 patches sit on the network backend rather than on the
    connection pool, which is where respx (and pytest-httpx2's `httpx2_mock`)
    installs its own patch. A mocked route is served by respx and never opens a
    socket, so this guard only fires for calls no test mocked at all.

    Credits: https://blog.jerrycodes.com/no-http-requests/
    """

    allowed_hosts = {"localhost", "127.0.0.1", "objectstorage", "objectstorage:9000"}
    original_urlopen = HTTPConnectionPool.urlopen

    def urlopen_mock(self, method, url, *args, **kwargs):
        if self.host in allowed_hosts:
            return original_urlopen(self, method, url, *args, **kwargs)

        raise RuntimeError(f"The test was about to {method} {self.scheme}://{self.host}{url}")

    monkeypatch.setattr("urllib3.connectionpool.HTTPConnectionPool.urlopen", urlopen_mock)

    original_connect_tcp = SyncBackend.connect_tcp
    original_connect_tcp_async = AnyIOBackend.connect_tcp

    def _refuse(host, port):
        """Raise unless the connection targets an allowed host."""
        if host not in allowed_hosts and f"{host}:{port}" not in allowed_hosts:
            raise RuntimeError(f"The test was about to connect to {host}:{port}")

    def connect_tcp_mock(self, host, port, *args, **kwargs):
        _refuse(host, port)
        return original_connect_tcp(self, host, port, *args, **kwargs)

    async def connect_tcp_async_mock(self, host, port, *args, **kwargs):
        _refuse(host, port)
        return await original_connect_tcp_async(self, host, port, *args, **kwargs)

    monkeypatch.setattr("httpcore._backends.sync.SyncBackend.connect_tcp", connect_tcp_mock)
    monkeypatch.setattr("httpcore._backends.anyio.AnyIOBackend.connect_tcp", connect_tcp_async_mock)

    original_connect_tcp2 = SyncBackend2.connect_tcp
    original_connect_tcp2_async = AnyIOBackend2.connect_tcp

    def connect_tcp2_mock(self, host, port, *args, **kwargs):
        _refuse(host, port)
        return original_connect_tcp2(self, host, port, *args, **kwargs)

    async def connect_tcp2_async_mock(self, host, port, *args, **kwargs):
        _refuse(host, port)
        return await original_connect_tcp2_async(self, host, port, *args, **kwargs)

    monkeypatch.setattr("httpcore2._backends.sync.SyncBackend.connect_tcp", connect_tcp2_mock)
    monkeypatch.setattr(
        "httpcore2._backends.anyio.AnyIOBackend.connect_tcp", connect_tcp2_async_mock
    )


@pytest.fixture(name="feature_flags", scope="function")
def feature_flags_fixture(settings):
    """
    Ease feature flags setting in tests by working on a copy
    to allow proper restore by SettingsWrapper after the test.
    """
    settings.FEATURE_FLAGS = settings.FEATURE_FLAGS.model_copy(deep=True)
    yield settings.FEATURE_FLAGS


@pytest.fixture(name="posthog", scope="function")
def posthog_fixture(settings):
    """Mock PostHog in tests to avoid real network calls."""
    settings.POSTHOG_KEY = {"id": "132456", "host": "https://eu.i.posthog-test.com"}

    posthog.api_key = settings.POSTHOG_KEY["id"]
    posthog.host = settings.POSTHOG_KEY["host"]

    yield posthog

    posthog.api_key = None
    posthog.host = None
