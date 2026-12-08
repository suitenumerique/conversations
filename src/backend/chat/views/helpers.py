"""Shared helpers for the chat views."""

from django.conf import settings
from django.utils.decorators import method_decorator

import structlog
from lasuite.oidc_login.decorators import refresh_oidc_access_token

logger = structlog.get_logger(__name__)


def conditional_refresh_oidc_token(func):
    """
    Conditionally apply refresh_oidc_access_token decorator.

    The decorator is only applied if OIDC_STORE_REFRESH_TOKEN is True, meaning
    we can actually refresh something. Broader settings checks are done in settings.py.
    """
    if settings.OIDC_STORE_REFRESH_TOKEN:
        return method_decorator(refresh_oidc_access_token)(func)

    return func
