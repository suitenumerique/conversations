"""Users of a project in the admin: listed, counted, searchable and editable."""

from django.db import connection
from django.test.utils import CaptureQueriesContext
from django.urls import reverse

import pytest

from core.factories import UserFactory

from chat.factories import (
    ChatProjectAccessFactory,
    ChatProjectFactory,
    ChatProjectInvitationFactory,
)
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


def test_admin_add_project_requires_a_creator(admin_client):
    """A project added without a creator would have no owner: the form refuses it."""
    response = admin_client.post(
        reverse("admin:chat_chatproject_add"),
        {**project_form(UserFactory()), "owner": "", **accesses_formsets()},
    )

    assert response.status_code == 200
    assert response.context["adminform"].form.errors["owner"] == ["This field is required."]
    assert not ChatProject.objects.exists()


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


def _post_roles(admin_client, project, roles):
    """Save the project's change page with `roles`, one per existing access, oldest first."""
    accesses = project.accesses.order_by("created_at")
    return admin_client.post(
        reverse("admin:chat_chatproject_change", args=[project.pk]),
        {
            **project_form(project.owner, title=project.title),
            **accesses_formsets(
                existing=[
                    {"id": str(access.pk), "project": str(project.pk), **row}
                    for access, row in zip(accesses, roles, strict=True)
                ]
            ),
        },
    )


def test_admin_change_project_refuses_demoting_the_last_owner(admin_client):
    """A project keeps at least one owner: demoting the only one is refused."""
    project = ChatProjectFactory()
    ChatProjectAccessFactory(project=project, role=ProjectRoleChoices.ADMIN)

    response = _post_roles(
        admin_client,
        project,
        [{"role": ProjectRoleChoices.MEMBER}, {"role": ProjectRoleChoices.ADMIN}],
    )

    assert response.status_code == 200
    assert "A project needs at least one owner" in response.content.decode()
    assert project.accesses.get(user=project.owner).role == ProjectRoleChoices.OWNER


def test_admin_demotion_cancels_the_invitations_they_can_no_longer_send(admin_client):
    """A demoted owner cannot come back through an owner invitation they sent."""
    project = ChatProjectFactory()
    demoted = ChatProjectAccessFactory(project=project, role=ProjectRoleChoices.OWNER)
    ChatProjectInvitationFactory(
        project=project, issuer=demoted.user, role=ProjectRoleChoices.OWNER
    )
    still_allowed = ChatProjectInvitationFactory(
        project=project, issuer=demoted.user, role=ProjectRoleChoices.MEMBER
    )
    from_the_owner = ChatProjectInvitationFactory(
        project=project, issuer=project.owner, role=ProjectRoleChoices.OWNER
    )

    response = _post_roles(
        admin_client,
        project,
        [{"role": ProjectRoleChoices.OWNER}, {"role": ProjectRoleChoices.ADMIN}],
    )

    assert response.status_code == 302
    demoted.refresh_from_db()
    assert demoted.role == ProjectRoleChoices.ADMIN
    assert list(project.invitations.order_by("created_at")) == [still_allowed, from_the_owner]


def test_admin_change_project_refuses_the_same_access_twice(admin_client):
    """An access sent twice, once as owner and once as member, cannot hide a demotion."""
    project = ChatProjectFactory()
    owner_access = project.accesses.get()
    row = {"id": str(owner_access.pk), "project": str(project.pk)}

    response = admin_client.post(
        reverse("admin:chat_chatproject_change", args=[project.pk]),
        {
            **project_form(project.owner, title=project.title),
            **accesses_formsets(
                existing=[
                    {**row, "role": ProjectRoleChoices.OWNER},
                    {**row, "role": ProjectRoleChoices.MEMBER},
                ]
            ),
        },
    )

    assert response.status_code == 200
    assert "An access is listed twice" in response.content.decode()
    owner_access.refresh_from_db()
    assert owner_access.role == ProjectRoleChoices.OWNER


def test_admin_change_project_refuses_an_access_of_another_project(admin_client):
    """An owner row taken from another project cannot hide the demotion of the only owner."""
    project = ChatProjectFactory()
    owner_access = project.accesses.get()
    foreign_access = ChatProjectFactory().accesses.get()

    response = admin_client.post(
        reverse("admin:chat_chatproject_change", args=[project.pk]),
        {
            **project_form(project.owner, title=project.title),
            **accesses_formsets(
                existing=[
                    {
                        "id": str(owner_access.pk),
                        "project": str(project.pk),
                        "role": ProjectRoleChoices.MEMBER,
                    },
                    {
                        "id": str(foreign_access.pk),
                        "project": str(project.pk),
                        "role": ProjectRoleChoices.OWNER,
                    },
                ]
            ),
        },
    )

    assert response.status_code == 200
    assert "An access is listed twice or belongs to another project" in response.content.decode()
    owner_access.refresh_from_db()
    assert owner_access.role == ProjectRoleChoices.OWNER


def test_admin_change_project_demotes_an_owner_when_another_stays(admin_client):
    """Ownership moves in two steps: once another owner exists, the first can step down."""
    project = ChatProjectFactory()
    ChatProjectAccessFactory(project=project, role=ProjectRoleChoices.OWNER)

    response = _post_roles(
        admin_client,
        project,
        [{"role": ProjectRoleChoices.MEMBER}, {"role": ProjectRoleChoices.OWNER}],
    )

    assert response.status_code == 302
    assert project.accesses.get(user=project.owner).role == ProjectRoleChoices.MEMBER


def test_admin_change_project_cannot_delete_an_access(admin_client):
    """Removing a user is not done in the admin: a DELETE box is ignored."""
    project = ChatProjectFactory()
    member = ChatProjectAccessFactory(project=project, role=ProjectRoleChoices.MEMBER)

    response = _post_roles(
        admin_client,
        project,
        [{"role": ProjectRoleChoices.OWNER}, {"role": ProjectRoleChoices.MEMBER, "DELETE": "on"}],
    )

    assert response.status_code == 302
    assert project.accesses.filter(pk=member.pk).exists()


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


def _post_added(admin_client, project, added):
    """Save the project's change page unchanged, adding the users of `added`."""
    accesses = project.accesses.order_by("created_at")
    return admin_client.post(
        reverse("admin:chat_chatproject_change", args=[project.pk]),
        {
            **project_form(project.owner, title=project.title),
            **accesses_formsets(
                existing=[
                    {"id": str(access.pk), "project": str(project.pk), "role": access.role}
                    for access in accesses
                ],
                added=added,
            ),
        },
    )


def test_admin_change_project_refuses_adding_a_user_who_already_has_an_access(admin_client):
    """Adding a project's member again is a form error, not a server error."""
    project = ChatProjectFactory()
    member = ChatProjectAccessFactory(project=project, role=ProjectRoleChoices.MEMBER)

    response = _post_added(
        admin_client, project, [{"user": str(member.user.pk), "role": ProjectRoleChoices.ADMIN}]
    )

    assert response.status_code == 200
    assert "already has an access to this project" in response.content.decode()
    member.refresh_from_db()
    assert member.role == ProjectRoleChoices.MEMBER


def test_admin_change_project_refuses_adding_the_same_user_twice(admin_client):
    """The same new user on two rows is refused."""
    project = ChatProjectFactory()
    newcomer = UserFactory()

    response = _post_added(
        admin_client,
        project,
        [
            {"user": str(newcomer.pk), "role": ProjectRoleChoices.MEMBER},
            {"user": str(newcomer.pk), "role": ProjectRoleChoices.ADMIN},
        ],
    )

    assert response.status_code == 200
    assert not project.accesses.filter(user=newcomer).exists()


def test_admin_change_project_locks_the_project_and_its_accesses(admin_client):
    """Saving roles locks the rows the owner check reads, so concurrent saves queue up."""
    project = ChatProjectFactory()

    with CaptureQueriesContext(connection) as queries:
        response = _post_roles(admin_client, project, [{"role": ProjectRoleChoices.OWNER}])

    assert response.status_code == 302
    locks = [q["sql"] for q in queries.captured_queries if "FOR UPDATE" in q["sql"]]
    assert [('"chat_chatproject"' in sql, '"chat_chatprojectaccess"' in sql) for sql in locks] == [
        (True, False),
        (False, True),
    ]
