"""The user's session, as the import worker sees it.

The worker gets the session key only, never the access token: the token stays
out of the broker and the task arguments, and the worker always uses the one the
session holds now, refreshed or revoked since the import started.
"""

from importlib import import_module

from django.conf import settings
from django.contrib.sessions.backends.base import SessionBase


def load_user_session(session_key: str) -> SessionBase | None:
    """Load the session ``session_key`` from the store; None if empty or expired."""
    if not session_key:
        return None
    session = import_module(settings.SESSION_ENGINE).SessionStore(session_key)
    # An unknown or expired key loads as an empty session.
    if not session.load():
        return None
    return session


class LiveSession:  # pylint: disable=too-few-public-methods
    """A session read from the store on every access.

    Handed to ``DocsClient`` in place of a request session: each Docs call reads
    the current ``oidc_access_token``, so a session that expires mid-import stops
    the next call before it reaches Docs.
    """

    def __init__(self, session_key: str):
        self.session_key = session_key

    def get(self, key, default=None):
        """Read ``key`` from the stored session as it is now."""
        session = load_user_session(self.session_key)
        return default if session is None else session.get(key, default)
