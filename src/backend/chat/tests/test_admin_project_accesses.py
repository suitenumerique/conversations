"""Users of a project in the admin: listed, counted, searchable and editable."""

from django.db import connection
from django.test.utils import CaptureQueriesContext
from django.urls import reverse

import pytest

from core.factories import UserFactory

from chat.factories import ChatProjectAccessFactory, ChatProjectFactory
from chat.models import ChatProject, ChatProjectAccess, ProjectRoleChoices

pytestmark = pytest.mark.django_db


@pytest.fixture(name="admin_client")
def fixture_admin_client(client):
    """A client logged in as a superuser."""
    client.force_login(UserFactory(is_staff=True, is_superuser=True))
    return client


def inline_formset(prefix, rows, initial):
    """POST data of one inline, one dict per row, the first `initial` ones existing."""
    data = {
        f"{prefix}-TOTAL_FORMS": str(len(rows)),
        f"{prefix}-INITIAL_FORMS": str(initial),
        f"{prefix}-MIN_NUM_FORMS": "0",
        f"{prefix}-MAX_NUM_FORMS": "1000",
    }
    for index, row in enumerate(rows):
        for key, value in row.items():
            data[f"{prefix}-{index}-{key}"] = value
    return data


def accesses_formsets(existing=(), added=()):
    """POST data of the two accesses inlines: existing accesses, then added users."""
    return {
        **inline_formset("accesses", existing, initial=len(existing)),
        **inline_formset("accesses-2", added, initial=0),
    }


def project_form(owner, **overrides):
    """POST data of the project form."""
    return {
        "owner": str(owner.pk),
        "title": "Budget",
        "icon": "folder",
        "color": "color_1",
        "llm_instructions": "",
        "collection_id": "",
        **overrides,
    }


def test_admin_add_project_gives_the_creator_the_owner_role(admin_client):
    """A project created in the admin is visible to its creator, as owner."""
    creator = UserFactory()

    response = admin_client.post(
        reverse("admin:chat_chatproject_add"), {**project_form(creator), **accesses_formsets()}
    )

    assert response.status_code == 302
    project = ChatProject.objects.get(owner=creator)
    assert list(project.accesses.values_list("user", "role")) == [
        (creator.pk, ProjectRoleChoices.OWNER)
    ]


def test_admin_add_project_keeps_the_creator_owner_when_the_inline_says_otherwise(
    admin_client,
):
    """Listing the creator as member in the inline still makes them owner, once."""
    creator = UserFactory()
    member = UserFactory()

    response = admin_client.post(
        reverse("admin:chat_chatproject_add"),
        {
            **project_form(creator),
            **accesses_formsets(
                added=[
                    {"user": str(creator.pk), "role": ProjectRoleChoices.MEMBER},
                    {"user": str(member.pk), "role": ProjectRoleChoices.MEMBER},
                ]
            ),
        },
    )

    assert response.status_code == 302
    project = ChatProject.objects.get(owner=creator)
    assert sorted(project.accesses.values_list("user", "role")) == sorted(
        [(creator.pk, ProjectRoleChoices.OWNER), (member.pk, ProjectRoleChoices.MEMBER)]
    )


def test_admin_change_project_lists_its_users(admin_client):
    """The change page shows every user of the project with their role."""
    project = ChatProjectFactory()  # gives its owner the owner access
    owner = project.owner
    member = ChatProjectAccessFactory(project=project, role="member").user

    response = admin_client.get(reverse("admin:chat_chatproject_change", args=[project.pk]))

    assert response.status_code == 200
    content = response.content.decode()
    assert str(owner) in content
    assert str(member) in content


def test_admin_change_project_edits_roles_and_adds_users_but_not_the_creator(admin_client):
    """Support can change a role and add a user; the creator field cannot be moved."""
    project = ChatProjectFactory()
    creator = project.owner
    owner_access = project.accesses.get(user=creator)
    member_access = ChatProjectAccessFactory(project=project, role="member")
    someone_else = UserFactory()
    newcomer = UserFactory()

    response = admin_client.post(
        reverse("admin:chat_chatproject_change", args=[project.pk]),
        {
            **project_form(someone_else, title=project.title),
            **accesses_formsets(
                existing=[
                    {
                        "id": str(owner_access.pk),
                        "project": str(project.pk),
                        "role": ProjectRoleChoices.OWNER,
                    },
                    {
                        "id": str(member_access.pk),
                        "project": str(project.pk),
                        "role": ProjectRoleChoices.ADMIN,
                    },
                ],
                added=[{"user": str(newcomer.pk), "role": ProjectRoleChoices.MEMBER}],
            ),
        },
    )

    assert response.status_code == 302
    project.refresh_from_db()
    assert project.owner == creator
    member_access.refresh_from_db()
    assert member_access.role == ProjectRoleChoices.ADMIN
    assert project.accesses.get(user=newcomer).role == ProjectRoleChoices.MEMBER
    assert not ChatProjectAccess.objects.filter(user=someone_else).exists()


def test_admin_changelist_counts_users_and_finds_projects_by_user_email(admin_client):
    """Searching a user's email finds their projects, with every user still counted."""
    project = ChatProjectFactory()
    member = ChatProjectAccessFactory(
        project=project, user=UserFactory(email="member@example.com")
    ).user
    ChatProjectFactory()  # a project the member has no access to

    response = admin_client.get(reverse("admin:chat_chatproject_changelist"), {"q": member.email})

    assert response.status_code == 200
    assert [p.pk for p in response.context["cl"].result_list] == [project.pk]
    assert [p.users_count for p in response.context["cl"].result_list] == [2]


def test_admin_change_project_query_count_does_not_grow_with_its_users(
    admin_client, django_assert_num_queries
):
    """The page loads each user with its access, not in a query per row."""
    small = ChatProjectFactory()
    large = ChatProjectFactory()
    ChatProjectAccessFactory.create_batch(10, project=large)
    url = "admin:chat_chatproject_change"
    admin_client.get(reverse(url, args=[small.pk]))  # warms per-process caches

    with CaptureQueriesContext(connection) as small_queries:
        admin_client.get(reverse(url, args=[small.pk]))
    with django_assert_num_queries(len(small_queries)):
        admin_client.get(reverse(url, args=[large.pk]))


def test_admin_changelist_query_count_does_not_grow_with_projects(
    admin_client, django_assert_num_queries
):
    """Counting users happens inside the page query, not in a query per project."""
    ChatProjectFactory()
    url = reverse("admin:chat_chatproject_changelist")
    admin_client.get(url)  # warms per-process caches

    with CaptureQueriesContext(connection) as one_project:
        admin_client.get(url)
    for _ in range(10):
        ChatProjectAccessFactory.create_batch(3, project=ChatProjectFactory())
    with django_assert_num_queries(len(one_project)):
        admin_client.get(url)
