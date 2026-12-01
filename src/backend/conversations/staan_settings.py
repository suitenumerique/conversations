"""Django configuration mixin for Staan settings."""

from configurations import values
from lasuite.configuration.values import SecretFileValue


class StaanSettings:
    """Staan settings for web_search_staan tool."""

    STAAN_API_KEY = SecretFileValue(
        default=None,
        environ_name="STAAN_API_KEY",
        environ_prefix=None,
    )
    STAAN_API_TIMEOUT = values.PositiveIntegerValue(
        default=20,
        environ_name="STAAN_API_TIMEOUT",
        environ_prefix=None,
    )
    STAAN_SEARCH_EXTRA_SNIPPETS = values.BooleanValue(
        default=True,
        environ_name="STAAN_SEARCH_EXTRA_SNIPPETS",
        environ_prefix=None,
    )
    STAAN_MAX_SNIPPETS_PER_URL = values.PositiveIntegerValue(
        default=3,
        help_text=(
            "Maximum number of scored chunks the API returns per url (Staan allows 1 to 10). "
            "This is the only lever on how much text a search sends to the model: chunks are "
            "300 to 1800 characters, so a search costs roughly 10 x (1 + this) x 1000 characters."
        ),
        environ_name="STAAN_MAX_SNIPPETS_PER_URL",
        environ_prefix=None,
    )
    STAAN_MIN_SNIPPET_SCORE = values.FloatValue(
        default=0.1,
        help_text="Minimum relevance score for a chunk to be returned by the API (0 to 1)",
        environ_name="STAAN_MIN_SNIPPET_SCORE",
        environ_prefix=None,
    )
    STAAN_EXCLUDE_DOMAINS = values.ListValue(
        default=None,
        help_text=(
            "Domains sent as exclude_domains on every search (max 20, lowercase, no scheme "
            "or www). Any value routes Staan to its fresher index: example.invalid (RFC "
            "2606) gets it without excluding a real site. Unset, no filter is sent."
        ),
        environ_name="STAAN_EXCLUDE_DOMAINS",
        environ_prefix=None,
    )
