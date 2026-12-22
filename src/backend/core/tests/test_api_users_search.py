"""Searching users to share a project with: GET /api/v1.0/users/?q=..."""

from unittest.mock import patch

from django.core.cache import cache

import pytest
from rest_framework import status
from rest_framework.throttling import SimpleRateThrottle

from core.factories import UserFactory
from core.feature_flags.flags import FeatureToggle

from chat.factories import ChatProjectAccessFactory, ChatProjectFactory
from chat.tests.utils import LostUpdateCache, throttle_rates

pytestmark = pytest.mark.django_db

URL = "/api/v1.0/users/"


@pytest.fixture(name="sharing_enabled")
def fixture_sharing_enabled(feature_flags):
    """Turn the project sharing flag on for everyone."""
    feature_flags.project_sharing = FeatureToggle.ENABLED
    return feature_flags


def _ids(response):
    return [user["id"] for user in response.json()]


def test_search_anonymous(api_client):
    """Anonymous users cannot search."""
    response = api_client.get(URL, {"q": "someone"})

    assert response.status_code == status.HTTP_401_UNAUTHORIZED


def test_search_without_flag(api_client, feature_flags):
    """Search only exists for users who can share projects."""
    feature_flags.project_sharing = FeatureToggle.DISABLED
    api_client.force_login(UserFactory())

    response = api_client.get(URL, {"q": "someone"})

    assert response.status_code == status.HTTP_403_FORBIDDEN


@pytest.mark.usefixtures("sharing_enabled")
def test_search_without_query_is_empty(api_client):
    """No query, no users."""
    UserFactory(email="ada@example.com")
    api_client.force_login(UserFactory(email="me@example.com"))

    response = api_client.get(URL)

    assert response.status_code == status.HTTP_200_OK
    assert response.json() == []


@pytest.mark.usefixtures("sharing_enabled")
def test_search_query_too_long(api_client):
    """A query longer than any email is refused, before reaching levenshtein()."""
    api_client.force_login(UserFactory(email="me@example.com"))

    response = api_client.get(URL, {"q": f"{'a' * 250}@example.com"})

    assert response.status_code == status.HTTP_400_BAD_REQUEST
    assert response.json() == {"q": ["Type at most 254 characters."]}


@pytest.mark.usefixtures("sharing_enabled")
def test_search_query_too_short(api_client, settings):
    """A query below the minimum length is refused."""
    settings.API_USERS_SEARCH_QUERY_MIN_LENGTH = 3
    api_client.force_login(UserFactory(email="me@example.com"))

    response = api_client.get(URL, {"q": "ad"})

    assert response.status_code == status.HTTP_400_BAD_REQUEST


@pytest.mark.usefixtures("sharing_enabled")
def test_search_returns_only_public_fields(api_client):
    """Results never expose the OIDC sub, language or preferences of other users."""
    other = UserFactory(email="ada.lovelace@example.com", full_name="Ada Lovelace")
    api_client.force_login(UserFactory(email="me@example.com"))

    response = api_client.get(URL, {"q": "ada.lovelace@example.com"})

    assert response.json() == [
        {
            "id": str(other.pk),
            "email": "ada.lovelace@example.com",
            "full_name": "Ada Lovelace",
            "short_name": other.short_name,
        }
    ]


@pytest.mark.usefixtures("sharing_enabled")
def test_search_email_finds_strangers_by_exact_email_only(api_client):
    """An email query finds a user of any domain by their exact email, not by a close one.

    Otherwise guessed emails could be used to enumerate accounts.
    """
    exact = UserFactory(email="ada.lovelace@other.fr")
    UserFactory(email="ada.lovelaec@other.fr")
    api_client.force_login(UserFactory(email="me@example.com"))

    response = api_client.get(URL, {"q": "ada.lovelace@other.fr"})
    assert _ids(response) == [str(exact.pk)]

    response = api_client.get(URL, {"q": "ada.lovelac@other.fr"})
    assert _ids(response) == []


@pytest.mark.usefixtures("sharing_enabled")
def test_search_email_tolerates_typos_on_same_domain_and_project_mates(api_client):
    """An email query within a few typos finds colleagues and project mates, closest first."""
    me = UserFactory(email="me@example.com")
    colleague = UserFactory(email="ada.lovelace@example.com")
    further_colleague = UserFactory(email="ada.lavelaec@example.com")
    UserFactory(email="grace.hopper@example.com")
    mate = UserFactory(email="alan.turing@other.fr")
    project = ChatProjectFactory(owner=me)
    ChatProjectAccessFactory(project=project, user=mate)
    api_client.force_login(me)

    response = api_client.get(URL, {"q": "ada.lovelac@example.com"})
    assert _ids(response) == [str(colleague.pk), str(further_colleague.pk)]

    response = api_client.get(URL, {"q": "alan.turin@other.fr"})
    assert _ids(response) == [str(mate.pk)]


@pytest.mark.usefixtures("sharing_enabled")
def test_search_name_finds_same_domain_and_project_mates_only(api_client):
    """A name query only finds users of the caller's domain or sharing a project with them.

    Anyone else stays hidden, so names cannot be used to enumerate accounts.
    """
    me = UserFactory(email="me@example.com")
    colleague = UserFactory(email="ada.colleague@example.com", full_name="Ada Colleague")
    mate = UserFactory(email="ada.mate@other.fr", full_name="Ada Mate")
    UserFactory(email="ada.stranger@other.fr", full_name="Ada Stranger")
    project = ChatProjectFactory(owner=me)
    ChatProjectAccessFactory(project=project, user=mate)
    api_client.force_login(me)

    response = api_client.get(URL, {"q": "Ada"})

    assert sorted(_ids(response)) == sorted([str(colleague.pk), str(mate.pk)])


@pytest.mark.usefixtures("sharing_enabled")
def test_search_ignores_accents(api_client):
    """Accents do not matter, in the query nor in names."""
    helene = UserFactory(email="h.durand@example.com", full_name="Hélène Durand")
    api_client.force_login(UserFactory(email="me@example.com"))

    response = api_client.get(URL, {"q": "helene"})

    assert _ids(response) == [str(helene.pk)]


@pytest.mark.usefixtures("sharing_enabled")
def test_search_expands_letters_in_the_query_like_in_names(api_client):
    """A query with œ matches the name it is in: both sides expand œ to oe alike."""
    colleague = UserFactory(email="a.boeuf@example.com", full_name="Anne Bœuf")
    api_client.force_login(UserFactory(email="me@example.com"))

    response = api_client.get(URL, {"q": "Bœuf"})

    assert _ids(response) == [str(colleague.pk)]


@pytest.mark.usefixtures("sharing_enabled")
def test_search_by_email_with_sharp_s(api_client):
    """An email with ß in its domain is found by its address: both sides expand ß alike."""
    user = UserFactory(email="ada@großeßtraße.example.com")
    api_client.force_login(UserFactory(email="me@other.org"))

    response = api_client.get(URL, {"q": "ada@großeßtraße.example.com"})

    assert _ids(response) == [str(user.pk)]


@pytest.mark.usefixtures("sharing_enabled")
def test_search_by_email_past_the_levenshtein_limit(api_client):
    """An email longer than levenshtein() accepts once unaccented is skipped, not an error."""
    UserFactory(email="a" * 64 + "@" + ".".join(["ß" * 40] * 4) + ".com")
    api_client.force_login(UserFactory(email="me@other.org"))
    # Close to the unaccented email (ß -> ss), so the row reaches levenshtein()
    query = ("a" * 64 + "@" + ".".join(["ss" * 40] * 4))[:254]

    response = api_client.get(URL, {"q": query})

    assert response.status_code == status.HTTP_200_OK
    assert response.json() == []


@pytest.mark.usefixtures("sharing_enabled")
def test_search_skips_inactive_users(api_client):
    """Deactivated accounts cannot be found."""
    UserFactory(email="ada@example.com", full_name="Ada", is_active=False)
    api_client.force_login(UserFactory(email="me@example.com"))

    response = api_client.get(URL, {"q": "ada@example.com"})

    assert response.json() == []


@pytest.mark.usefixtures("sharing_enabled")
def test_search_is_limited(api_client, settings):
    """At most API_USERS_LIST_LIMIT users come back."""
    settings.API_USERS_LIST_LIMIT = 2
    for index in range(4):
        UserFactory(email=f"ada{index}@example.com", full_name=f"Ada {index}")
    api_client.force_login(UserFactory(email="me@example.com"))

    response = api_client.get(URL, {"q": "Ada"})

    assert len(response.json()) == 2


@pytest.mark.usefixtures("sharing_enabled")
def test_search_excludes_project_members(api_client):
    """With project_id, people who already have access are left out."""
    me = UserFactory(email="me@example.com")
    member = UserFactory(email="ada.member@example.com", full_name="Ada Member")
    outsider = UserFactory(email="ada.outsider@example.com", full_name="Ada Outsider")
    project = ChatProjectFactory(owner=me)
    ChatProjectAccessFactory(project=project, user=member)
    api_client.force_login(me)

    response = api_client.get(URL, {"q": "Ada", "project_id": str(project.pk)})

    assert _ids(response) == [str(outsider.pk)]


@pytest.mark.usefixtures("sharing_enabled")
def test_search_project_id_of_another_project_is_refused(api_client):
    """project_id must be a project of the caller, or it would reveal its members."""
    UserFactory(email="ada.member@example.com", full_name="Ada Member")
    project = ChatProjectFactory()
    api_client.force_login(UserFactory(email="me@example.com"))

    response = api_client.get(URL, {"q": "Ada", "project_id": str(project.pk)})

    assert response.status_code == status.HTTP_400_BAD_REQUEST


@pytest.mark.usefixtures("sharing_enabled")
@pytest.mark.parametrize(
    "rates",
    [
        {"user_list_burst": "1/minute", "user_list_sustained": "100/hour"},
        {"user_list_burst": "100/minute", "user_list_sustained": "1/hour"},
    ],
)
def test_search_throttle_holds_when_a_concurrent_write_is_lost(api_client, rates):
    """Parallel searches cannot go past either rate."""
    api_client.force_login(UserFactory(email="me@example.com"))

    with throttle_rates(**rates), patch.object(SimpleRateThrottle, "cache", LostUpdateCache(cache)):
        first = api_client.get(URL, {"q": "someone"})
        second = api_client.get(URL, {"q": "someone"})

    assert first.status_code == status.HTTP_200_OK
    assert second.status_code == status.HTTP_429_TOO_MANY_REQUESTS
