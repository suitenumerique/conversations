"""Replacing a project file: the old one goes only once the new one is usable."""

from io import BytesIO
from unittest import mock

from django.core.files.base import ContentFile
from django.core.files.storage import default_storage

import httpx
import pytest
import respx
from rest_framework import status

from core.file_upload.enums import AttachmentStatus

from chat import factories, models
from chat.enums import AttachmentIndexState
from chat.malware_detection import project_unsafe_attachment_callback
from chat.services.project_attachments import finish_replacement
from chat.services.storage import bulk_delete_s3_blobs
from chat.tasks import index_project_attachment_task
from chat.views.attachments import inspect_stored_file

pytestmark = pytest.mark.django_db

ALBERT_URL = "https://albert.api.etalab.gouv.fr"


@pytest.fixture(name="albert_settings")
def fixture_albert_settings(settings):
    """Index through Albert, at a URL respx can mock."""
    settings.RAG_DOCUMENT_SEARCH_BACKEND = (
        "chat.agent_rag.document_rag_backends.albert_rag_backend.AlbertRagBackend"
    )
    settings.RAG_DOCUMENT_PARSER = "chat.agent_rag.document_converter.parser.AlbertParser"
    settings.ALBERT_API_URL = ALBERT_URL
    settings.ALBERT_API_KEY = "albert-api-key"
    return settings


def _url(project, suffix=""):
    return f"/api/v1.0/projects/{project.pk!s}/attachments/{suffix}"


def _stored(project, name, content, **fields):
    """A READY project file whose bytes are in storage."""
    key = default_storage.save(f"{project.pk}/attachments/{name}", ContentFile(content))
    return factories.ChatProjectAttachmentFactory(
        project=project,
        key=key,
        file_name=name,
        upload_state=AttachmentStatus.READY,
        **fields,
    )


# ------------------------------------------------------------------ #
# Upload
# ------------------------------------------------------------------ #


def test_create_records_the_file_it_replaces(api_client):
    """The new upload remembers the file it replaces; the old one stays for now."""
    old = factories.ChatProjectAttachmentFactory(content_type="text/plain")
    api_client.force_login(old.project.owner)

    response = api_client.post(
        _url(old.project),
        {"file_name": "notes.txt", "content_type": "text/plain", "replaces": str(old.pk)},
        format="json",
    )

    assert response.status_code == status.HTTP_201_CREATED
    new = models.ChatConversationAttachment.objects.get(pk=response.json()["id"])
    assert new.replaces == old
    assert models.ChatConversationAttachment.objects.filter(pk=old.pk).exists()


@pytest.mark.parametrize("kind", ["other_project", "companion", "unknown"])
def test_create_refuses_to_replace_a_file_outside_the_project(api_client, kind):
    """Only a listed file of the same project can be replaced."""
    project = factories.ChatProjectFactory()
    if kind == "other_project":
        target = str(factories.ChatProjectAttachmentFactory().pk)
    elif kind == "companion":
        original = factories.ChatProjectAttachmentFactory(project=project)
        target = str(
            factories.ChatProjectAttachmentFactory(
                project=project, content_type="text/markdown", conversion_from=original.key
            ).pk
        )
    else:
        target = "not-a-uuid"
    api_client.force_login(project.owner)

    response = api_client.post(
        _url(project),
        {"file_name": "notes.txt", "content_type": "text/plain", "replaces": target},
        format="json",
    )

    assert response.status_code == status.HTTP_400_BAD_REQUEST
    assert response.json() == {"replaces": ["Unknown file."]}
    assert not project.attachments.filter(file_name="notes.txt").exists()


def test_create_replacing_a_file_at_the_files_cap(api_client, settings):
    """At the cap, the replaced file does not count: the replacement takes its place."""
    settings.PROJECT_FILES_MAX_COUNT = 1
    old = factories.ChatProjectAttachmentFactory(content_type="application/pdf")
    api_client.force_login(old.project.owner)

    response = api_client.post(
        _url(old.project),
        {"file_name": "new.pdf", "content_type": "application/pdf", "replaces": str(old.pk)},
        format="json",
    )

    assert response.status_code == status.HTTP_201_CREATED


def test_create_two_replacements_at_the_files_cap(api_client, settings):
    """A file already being replaced does not count: two files can be replaced at once."""
    settings.PROJECT_FILES_MAX_COUNT = 2
    project = factories.ChatProjectFactory()
    olds = factories.ChatProjectAttachmentFactory.create_batch(
        2, project=project, content_type="application/pdf"
    )
    api_client.force_login(project.owner)

    responses = [
        api_client.post(
            _url(project),
            {
                "file_name": f"new-{index}.pdf",
                "content_type": "application/pdf",
                "replaces": str(old.pk),
            },
            format="json",
        )
        for index, old in enumerate(olds)
    ]

    assert [response.status_code for response in responses] == [status.HTTP_201_CREATED] * 2


@pytest.mark.parametrize(
    "fields",
    [
        {"upload_state": AttachmentStatus.READY, "index_state": AttachmentIndexState.FAILED},
        {"upload_state": AttachmentStatus.SUSPICIOUS},
        {"upload_state": AttachmentStatus.PENDING, "content_type": "image/png"},
    ],
    ids=["failed", "rejected", "other_kind"],
)
def test_create_at_the_files_cap_counts_a_file_not_really_being_replaced(
    api_client, settings, fields
):
    """A failed replacement deletes nothing, and one of another kind frees no room."""
    settings.PROJECT_FILES_MAX_COUNT = 1
    old = factories.ChatProjectAttachmentFactory(content_type="application/pdf")
    factories.ChatProjectAttachmentFactory(
        project=old.project, replaces=old, **{"content_type": "application/pdf", **fields}
    )
    api_client.force_login(old.project.owner)

    response = api_client.post(
        _url(old.project),
        {"file_name": "other.pdf", "content_type": "application/pdf"},
        format="json",
    )

    assert response.status_code == status.HTTP_400_BAD_REQUEST


def test_create_replacing_an_image_by_a_file_at_the_files_cap(api_client, settings):
    """An image frees no room among files: the files cap still applies."""
    settings.PROJECT_FILES_MAX_COUNT = 1
    project = factories.ChatProjectFactory()
    factories.ChatProjectAttachmentFactory(project=project, content_type="application/pdf")
    image = factories.ChatProjectAttachmentFactory(project=project, content_type="image/png")
    api_client.force_login(project.owner)

    response = api_client.post(
        _url(project),
        {"file_name": "new.pdf", "content_type": "application/pdf", "replaces": str(image.pk)},
        format="json",
    )

    assert response.status_code == status.HTTP_400_BAD_REQUEST
    assert "maximum of 1 files" in response.json()["content_type"][0]


@mock.patch("chat.views.attachments.malware_detection.analyse_file")
def test_backend_upload_records_the_file_it_replaces(_mock_malware, api_client, settings):
    """The backend upload takes `replaces` too, and its cap check skips the replaced file."""
    settings.PROJECT_FILES_MAX_COUNT = 1
    old = factories.ChatProjectAttachmentFactory(content_type="application/pdf")
    api_client.force_login(old.project.owner)
    file_obj = BytesIO(b"%PDF-1.4 new bytes")
    file_obj.name = "new.pdf"

    response = api_client.post(
        _url(old.project, "backend-upload/"),
        {"file": file_obj, "file_name": "new.pdf", "replaces": str(old.pk)},
        format="multipart",
    )

    assert response.status_code == status.HTTP_201_CREATED
    new = old.project.attachments.get(file_name="new.pdf")
    assert new.replaces == old
    default_storage.delete(new.key)


@mock.patch("chat.views.attachments.malware_detection.analyse_file")
def test_backend_upload_refuses_a_file_deleted_during_the_upload(mock_malware, api_client):
    """The replaced file may go while the new bytes are stored: nothing is left behind."""
    old = factories.ChatProjectAttachmentFactory(content_type="application/pdf")
    project = old.project
    api_client.force_login(project.owner)
    file_obj = BytesIO(b"%PDF-1.4 new bytes")
    file_obj.name = "new.pdf"
    stored_keys = []

    def delete_old_then_inspect(key, with_hash):
        stored_keys.append(key)
        models.ChatConversationAttachment.objects.filter(pk=old.pk).delete()
        return inspect_stored_file(key, with_hash)

    with mock.patch("chat.views.attachments.inspect_stored_file", delete_old_then_inspect):
        response = api_client.post(
            _url(project, "backend-upload/"),
            {"file": file_obj, "file_name": "new.pdf", "replaces": str(old.pk)},
            format="multipart",
        )

    assert response.status_code == status.HTTP_400_BAD_REQUEST
    assert response.json() == {"replaces": ["Unknown file."]}
    assert not project.attachments.exists()
    assert len(stored_keys) == 1
    assert not default_storage.exists(stored_keys[0])
    mock_malware.assert_not_called()


# ------------------------------------------------------------------ #
# Finishing the replacement
# ------------------------------------------------------------------ #


@respx.mock
@pytest.mark.usefixtures("albert_settings")
def test_indexed_replacement_deletes_the_old_file():
    """Once the new file is indexed, the old one is deleted, bytes and RAG document."""
    project = factories.ChatProjectFactory(collection_id="42")
    old = _stored(
        project,
        "old.txt",
        b"old content",
        content_type="text/plain",
        rag_document_id="7",
        index_state=AttachmentIndexState.INDEXED,
    )
    new = _stored(project, "new.txt", b"new content", content_type="text/plain", replaces=old)
    respx.post(f"{ALBERT_URL}/v1/documents").mock(
        return_value=httpx.Response(status.HTTP_201_CREATED, json={"id": 8})
    )
    old_document = respx.delete(f"{ALBERT_URL}/v1/documents/7").mock(
        return_value=httpx.Response(status.HTTP_204_NO_CONTENT)
    )

    index_project_attachment_task.delay(new.pk)

    new.refresh_from_db()
    assert new.index_state == AttachmentIndexState.INDEXED
    assert new.replaces is None
    assert not models.ChatConversationAttachment.objects.filter(pk=old.pk).exists()
    assert not default_storage.exists(old.key)
    assert old_document.called
    default_storage.delete(new.key)


def test_image_replacement_deletes_the_old_file_once_safe():
    """An image is never indexed: being safe is enough."""
    project = factories.ChatProjectFactory()
    old = _stored(project, "old.png", b"old", content_type="image/png")
    new = _stored(project, "new.png", b"new", content_type="image/png", replaces=old)

    index_project_attachment_task.delay(new.pk)

    assert not models.ChatConversationAttachment.objects.filter(pk=old.pk).exists()
    default_storage.delete(new.key)


@pytest.mark.parametrize("replaces_first", [True, False], ids=["same_file", "chain"])
def test_replacement_deletes_the_unfinished_one_before_it(replaces_first):
    """Replacing again after a failed replacement leaves only the last version."""
    project = factories.ChatProjectFactory()
    first = _stored(project, "first.png", b"first", content_type="image/png")
    failed = _stored(
        project,
        "failed.txt",
        b"failed",
        content_type="text/plain",
        index_state=AttachmentIndexState.FAILED,
        replaces=first,
    )
    last = _stored(
        project,
        "last.png",
        b"last",
        content_type="image/png",
        replaces=first if replaces_first else failed,
    )

    index_project_attachment_task.delay(last.pk)

    assert list(project.attachments.all()) == [last]
    default_storage.delete(last.key)


def test_replacement_finished_first_is_deleted_by_the_newer_one():
    """Two replacements of one file, finished in order: the newer one wins."""
    project = factories.ChatProjectFactory()
    old = _stored(project, "old.png", b"old", content_type="image/png")
    older = _stored(project, "older.png", b"older", content_type="image/png", replaces=old)
    newer = _stored(project, "newer.png", b"newer", content_type="image/png", replaces=old)

    index_project_attachment_task.delay(older.pk)

    newer.refresh_from_db()
    assert newer.replaces == older
    assert set(project.attachments.all()) == {older, newer}

    index_project_attachment_task.delay(newer.pk)

    assert list(project.attachments.all()) == [newer]
    default_storage.delete(newer.key)


def test_replacements_indexed_at_the_same_time_leave_the_newer_one():
    """The older one finishes while the newer one, already loaded, is being indexed."""
    project = factories.ChatProjectFactory()
    old = _stored(project, "old.png", b"old", content_type="image/png")
    older = _stored(project, "older.png", b"older", content_type="image/png", replaces=old)
    newer = _stored(project, "newer.png", b"newer", content_type="image/png", replaces=old)

    finish_replacement(older)
    # Still the instance loaded before: it names the first file, deleted since
    assert newer.replaces_id == old.pk
    finish_replacement(newer)

    assert list(project.attachments.all()) == [newer]
    default_storage.delete(newer.key)


def test_replacement_uploaded_during_the_cleanup_replaces_the_new_file():
    """A file still listed while it is cleaned up can be replaced: that upload follows."""
    project = factories.ChatProjectFactory()
    old = _stored(project, "old.png", b"old", content_type="image/png")
    new = _stored(project, "new.png", b"new", content_type="image/png", replaces=old)
    uploaded = []

    def upload_during_cleanup(keys):
        uploaded.append(
            _stored(project, "last.png", b"last", content_type="image/png", replaces=old)
        )
        bulk_delete_s3_blobs(keys)

    with mock.patch(
        "chat.services.project_attachments.bulk_delete_s3_blobs", upload_during_cleanup
    ):
        finish_replacement(new)

    last = uploaded[0]
    last.refresh_from_db()
    assert last.replaces == new

    finish_replacement(last)

    assert list(project.attachments.all()) == [last]
    default_storage.delete(last.key)


def test_replacement_deleted_during_the_cleanup():
    """Files uploaded on top of a replacement deleted meanwhile stand on their own."""
    project = factories.ChatProjectFactory()
    old = _stored(project, "old.png", b"old", content_type="image/png")
    new = _stored(project, "new.png", b"new", content_type="image/png", replaces=old)
    uploaded = []

    def upload_during_cleanup(keys):
        uploaded.append(
            _stored(project, "last.png", b"last", content_type="image/png", replaces=old)
        )
        models.ChatConversationAttachment.objects.filter(pk=new.pk).delete()
        bulk_delete_s3_blobs(keys)

    with mock.patch(
        "chat.services.project_attachments.bulk_delete_s3_blobs", upload_during_cleanup
    ):
        finish_replacement(new)

    last = uploaded[0]
    last.refresh_from_db()
    assert last.replaces is None
    assert list(project.attachments.all()) == [last]
    default_storage.delete(new.key)
    default_storage.delete(last.key)


def test_replacement_deleted_while_it_was_indexed_deletes_nothing():
    """A replacement the user deleted meanwhile leaves the old file in place."""
    project = factories.ChatProjectFactory()
    old = _stored(project, "old.png", b"old", content_type="image/png")
    new = _stored(project, "new.png", b"new", content_type="image/png", replaces=old)
    models.ChatConversationAttachment.objects.filter(pk=new.pk).delete()

    finish_replacement(new)

    assert list(project.attachments.all()) == [old]
    default_storage.delete(old.key)
    default_storage.delete(new.key)


@respx.mock
@pytest.mark.usefixtures("albert_settings")
def test_failed_indexing_keeps_the_old_file():
    """A replacement that cannot be indexed is not usable: the old file stays."""
    project = factories.ChatProjectFactory(collection_id="42")
    old = _stored(project, "old.txt", b"old", content_type="text/plain")
    new = _stored(project, "new.txt", b"new", content_type="text/plain", replaces=old)
    # Not transient: no retry
    respx.post(f"{ALBERT_URL}/v1/documents").mock(
        return_value=httpx.Response(status.HTTP_400_BAD_REQUEST)
    )

    index_project_attachment_task.delay(new.pk)

    new.refresh_from_db()
    assert new.index_state == AttachmentIndexState.FAILED
    assert new.replaces == old
    assert models.ChatConversationAttachment.objects.filter(pk=old.pk).exists()
    default_storage.delete(old.key)
    default_storage.delete(new.key)


def test_rejected_replacement_keeps_the_old_file():
    """A replacement the malware analysis rejects never replaces anything."""
    project = factories.ChatProjectFactory()
    old = factories.ChatProjectAttachmentFactory(project=project, content_type="text/plain")
    new = factories.ChatProjectAttachmentFactory(
        project=project,
        content_type="text/plain",
        upload_state=AttachmentStatus.ANALYZING,
        replaces=old,
    )

    project_unsafe_attachment_callback(new.key, {}, project_id=project.pk)

    new.refresh_from_db()
    assert new.upload_state == AttachmentStatus.SUSPICIOUS
    assert models.ChatConversationAttachment.objects.filter(pk=old.pk).exists()


def test_replacement_of_a_file_deleted_meanwhile_finishes_alone(api_client):
    """Deleting the old file first leaves a plain new file behind."""
    project = factories.ChatProjectFactory()
    old = _stored(project, "old.png", b"old", content_type="image/png")
    new = _stored(project, "new.png", b"new", content_type="image/png", replaces=old)
    api_client.force_login(project.owner)
    api_client.delete(_url(project, f"{old.pk}/"))

    index_project_attachment_task.delay(new.pk)

    new.refresh_from_db()
    assert new.replaces is None
    assert models.ChatConversationAttachment.objects.filter(pk=new.pk).exists()
    default_storage.delete(new.key)


def test_list_shows_which_file_a_replacement_replaces(api_client):
    """The list links a replacement to its old file, for the page to wait for the swap."""
    old = factories.ChatProjectAttachmentFactory()
    new = factories.ChatProjectAttachmentFactory(project=old.project, replaces=old)
    api_client.force_login(old.project.owner)

    response = api_client.get(_url(old.project))

    replaces = {item["id"]: item["replaces"] for item in response.json()}
    assert replaces == {str(old.pk): None, str(new.pk): str(old.pk)}
