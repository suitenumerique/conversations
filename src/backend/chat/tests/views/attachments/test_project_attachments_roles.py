"""Project attachments: every role lists them, only admins and owners change them."""

from io import BytesIO

from django.core.files.storage import default_storage

import pytest
from rest_framework import status

from core.factories import UserFactory
from core.file_upload.enums import AttachmentStatus

from chat.enums import AttachmentIndexState
from chat.factories import (
    ChatProjectAccessFactory,
    ChatProjectAttachmentFactory,
    ChatProjectFactory,
)
from chat.models import ChatConversationAttachment, ProjectRoleChoices

pytestmark = pytest.mark.django_db

CREATE_PAYLOAD = {"file_name": "notes.md", "size": 12, "content_type": "text/markdown"}


def _project_with(role):
    """Return a project and a user holding `role` on it (owned by someone else)."""
    project = ChatProjectFactory()
    user = UserFactory()
    ChatProjectAccessFactory(project=project, user=user, role=role)
    return project, user


@pytest.mark.parametrize("role", list(ProjectRoleChoices))
def test_list_with_any_role(api_client, role):
    """Every role sees the file list, including indexing status."""
    project, user = _project_with(role)
    attachment = ChatProjectAttachmentFactory(project=project, uploaded_by=project.owner)
    api_client.force_login(user)

    response = api_client.get(f"/api/v1.0/projects/{project.pk}/attachments/")

    assert response.status_code == status.HTTP_200_OK
    assert [a["id"] for a in response.json()] == [str(attachment.pk)]
    assert "index_state" in response.json()[0]


def test_list_without_access_is_not_found(api_client):
    """A non-member cannot list a project's files."""
    project = ChatProjectFactory()
    ChatProjectAttachmentFactory(project=project, uploaded_by=project.owner)
    api_client.force_login(UserFactory())

    response = api_client.get(f"/api/v1.0/projects/{project.pk}/attachments/")

    assert response.status_code == status.HTTP_404_NOT_FOUND


@pytest.mark.parametrize(
    ("role", "expected"),
    [
        (ProjectRoleChoices.MEMBER, status.HTTP_403_FORBIDDEN),
        (ProjectRoleChoices.ADMIN, status.HTTP_201_CREATED),
        (ProjectRoleChoices.OWNER, status.HTTP_201_CREATED),
    ],
)
def test_create_requires_admin(api_client, role, expected):
    """Only admins and owners add files."""
    project, user = _project_with(role)
    api_client.force_login(user)

    response = api_client.post(
        f"/api/v1.0/projects/{project.pk}/attachments/", CREATE_PAYLOAD, format="json"
    )

    assert response.status_code == expected


def test_backend_upload_by_member_is_forbidden(api_client):
    """A member cannot upload through the backend either."""
    project, member = _project_with(ProjectRoleChoices.MEMBER)
    api_client.force_login(member)
    file = BytesIO(b"# notes")
    file.name = "notes.md"

    response = api_client.post(
        f"/api/v1.0/projects/{project.pk}/attachments/backend-upload/",
        {"file": file},
        format="multipart",
    )

    assert response.status_code == status.HTTP_403_FORBIDDEN
    assert not ChatConversationAttachment.objects.filter(uploaded_by=member).exists()


def test_upload_ended_by_member_is_forbidden(api_client):
    """A member cannot finalize an upload."""
    project, member = _project_with(ProjectRoleChoices.MEMBER)
    attachment = ChatProjectAttachmentFactory(
        project=project, uploaded_by=project.owner, upload_state=AttachmentStatus.PENDING
    )
    api_client.force_login(member)

    response = api_client.post(
        f"/api/v1.0/projects/{project.pk}/attachments/{attachment.pk}/upload-ended/"
    )

    assert response.status_code == status.HTTP_403_FORBIDDEN


def test_cancel_upload_by_member_is_forbidden(api_client):
    """A member cannot cancel an upload."""
    project, member = _project_with(ProjectRoleChoices.MEMBER)
    attachment = ChatProjectAttachmentFactory(
        project=project, uploaded_by=project.owner, upload_state=AttachmentStatus.PENDING
    )
    api_client.force_login(member)

    response = api_client.post(
        f"/api/v1.0/projects/{project.pk}/attachments/{attachment.pk}/cancel-upload/"
    )

    assert response.status_code == status.HTTP_403_FORBIDDEN
    assert ChatConversationAttachment.objects.filter(pk=attachment.pk).exists()


def test_reindex_by_member_is_forbidden(api_client):
    """A member cannot retry a failed indexing."""
    project, member = _project_with(ProjectRoleChoices.MEMBER)
    attachment = ChatProjectAttachmentFactory(
        project=project, uploaded_by=project.owner, index_state=AttachmentIndexState.FAILED
    )
    api_client.force_login(member)

    response = api_client.post(
        f"/api/v1.0/projects/{project.pk}/attachments/{attachment.pk}/reindex/"
    )

    assert response.status_code == status.HTTP_403_FORBIDDEN
    attachment.refresh_from_db()
    assert attachment.index_state == AttachmentIndexState.FAILED


@pytest.mark.parametrize(
    ("role", "expected"),
    [
        (ProjectRoleChoices.MEMBER, status.HTTP_403_FORBIDDEN),
        (ProjectRoleChoices.ADMIN, status.HTTP_204_NO_CONTENT),
        (ProjectRoleChoices.OWNER, status.HTTP_204_NO_CONTENT),
    ],
)
def test_delete_requires_admin(api_client, role, expected):
    """Only admins and owners delete files, whoever uploaded them."""
    project, user = _project_with(role)
    attachment = ChatProjectAttachmentFactory(project=project, uploaded_by=project.owner)
    api_client.force_login(user)

    response = api_client.delete(f"/api/v1.0/projects/{project.pk}/attachments/{attachment.pk}/")

    assert response.status_code == expected
    assert ChatConversationAttachment.objects.filter(pk=attachment.pk).exists() is (
        expected == status.HTTP_403_FORBIDDEN
    )


@pytest.mark.parametrize("role", list(ProjectRoleChoices))
def test_media_auth_refuses_project_files_for_every_role(api_client, role):
    """No role can open a project file until a real malware scanner is in place."""
    project, user = _project_with(role)
    attachment = ChatProjectAttachmentFactory(
        project=project, uploaded_by=project.owner, upload_state=AttachmentStatus.READY
    )
    # A ready object in storage: only the permission check can refuse it.
    default_storage.connection.meta.client.put_object(
        Bucket=default_storage.bucket_name,
        Key=attachment.key,
        Body=b"content",
        Metadata={"status": AttachmentStatus.READY},
    )
    api_client.force_login(user)

    response = api_client.get(
        "/api/v1.0/chats/media-auth/",
        HTTP_X_ORIGINAL_URL=f"http://localhost/media/{attachment.key}",
    )

    assert response.status_code == status.HTTP_403_FORBIDDEN
