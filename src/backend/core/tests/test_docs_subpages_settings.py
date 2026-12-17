"""Tests for the DocsSubpagesSettings singleton."""

from django.contrib import admin

import pytest
from solo.admin import SingletonModelAdmin

from core.models import DocsSubpagesSettings

pytestmark = pytest.mark.django_db


def test_settings_defaults():
    """A fresh singleton exposes the limits decided for the Docs sub-pages import."""
    assert DocsSubpagesSettings.get_solo().as_limits() == {
        "max_depth": 5,
        "max_pages_per_import": 50,
        "max_pages_per_conversation": 100,
        "max_page_size": 1_000_000,
        "max_import_size": 5_000_000,
        "docs_requests_per_minute": 40,
        "fetch_concurrency": 3,
        "panel_page_size": 50,
    }


def test_settings_as_limits_reflects_admin_changes():
    """Limits edited at runtime are what the next import snapshots."""
    docs_settings = DocsSubpagesSettings.get_solo()
    docs_settings.max_pages_per_import = 10
    docs_settings.save()

    assert DocsSubpagesSettings.get_solo().as_limits()["max_pages_per_import"] == 10


def test_settings_registered_as_singleton_admin():
    """Admins edit the limits from the Django admin, without a redeploy."""
    assert isinstance(admin.site._registry[DocsSubpagesSettings], SingletonModelAdmin)  # pylint: disable=protected-access
