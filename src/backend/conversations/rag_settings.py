"""Django configuration mixin for RAG search settings."""

from configurations import values


class RagSettings:
    """Albert search settings, for documents and Brave web search pages."""

    # No method runs semantic search. The threshold is a cosine similarity, only sent
    # for semantic search.
    RAG_SEARCH_METHOD = values.Value(
        None,
        environ_name="RAG_SEARCH_METHOD",
        environ_prefix=None,
    )
    RAG_SEARCH_SCORE_THRESHOLD = values.FloatValue(
        0.6,
        environ_name="RAG_SEARCH_SCORE_THRESHOLD",
        environ_prefix=None,
    )
    RAG_SEARCH_RESULTS_COUNT = values.PositiveIntegerValue(
        4,
        environ_name="RAG_SEARCH_RESULTS_COUNT",
        environ_prefix=None,
    )
