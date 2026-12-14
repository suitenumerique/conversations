"""Tests for the RAG search settings validation in post_setup."""

import pytest

from conversations.settings import Base


@pytest.mark.parametrize(
    "name,value",
    [
        ("RAG_SEARCH_METHOD", "fuzzy"),
        ("RAG_SEARCH_SCORE_THRESHOLD", 60),
        ("RAG_SEARCH_RESULTS_COUNT", 0),
        ("RAG_SEARCH_RESULTS_COUNT", 101),
    ],
)
def test_invalid_search_settings_raise(name, value):
    """A value Albert would refuse must fail at boot rather than on every search."""
    test_settings = type("TestSettings", (Base,), {name: value})

    with pytest.raises(ValueError) as excinfo:
        test_settings().post_setup()

    assert name in str(excinfo.value)
