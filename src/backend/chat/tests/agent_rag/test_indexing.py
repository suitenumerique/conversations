"""Unit tests for project attachment RAG indexing."""

import io
import logging
import zipfile
from unittest import mock

from django.core.files.base import ContentFile
from django.core.files.storage import default_storage

import httpx
import pytest
import respx
from rest_framework import status

from core.file_upload.enums import AttachmentStatus

from chat import factories, malware_detection
from chat.agent_rag import indexing
from chat.agent_rag.indexing import index_project_attachment, is_indexable_for_rag
from chat.enums import AttachmentIndexState
from chat.models import ChatConversationAttachment

pytestmark = pytest.mark.django_db

DOCX_CONTENT_TYPE = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"


@pytest.fixture(autouse=True)
def ai_settings(settings):
    """Configure Albert backend + parser for the indexing tests."""
    return settings


@pytest.fixture(name="project_text_attachment")
def fixture_project_text_attachment():
    """Real project attachment with content stored in default_storage.

    Marked READY so it is eligible for indexing - the malware safe-callback
    flips this state in production before invoking `index_project_attachment`.
    """
    saved_name = default_storage.save("project-rag-test.txt", ContentFile(b"Hello project content"))
    attachment = factories.ChatProjectAttachmentFactory(
        key=saved_name,
        file_name="hello.txt",
        content_type="text/plain",
        upload_state=AttachmentStatus.READY,
    )
    yield attachment
    default_storage.delete(saved_name)


@pytest.mark.django_db(transaction=True)
@pytest.mark.parametrize("replace_during_index", [False, True])
def test_index_does_not_leave_old_content_when_project_file_is_replaced(
    monkeypatch, project_text_attachment, replace_during_index
):
    """Keep normal indexing results and discard storage after a concurrent swap."""
    original = project_text_attachment
    original.content_type = "application/pdf"
    original.save(update_fields=["content_type"])
    candidate = factories.ChatProjectAttachmentFactory(
        project=original.project,
        replaces=original,
        upload_state=AttachmentStatus.ANALYZING,
    )
    backend = mock.Mock()
    monkeypatch.setattr(indexing, "_ensure_project_collection", mock.Mock(return_value=backend))
    monkeypatch.setattr(malware_detection.index_project_attachment_task, "delay", mock.Mock())

    def store_after_read(_backend, *, content, **_kwargs):
        assert content == b"Hello project content"
        if replace_during_index:
            malware_detection.project_safe_attachment_callback(
                candidate.key, project_id=original.project_id
            )
        return "Parsed original content", "stored-document"

    monkeypatch.setattr(indexing, "parse_and_store_with_retry", store_after_read)
    index_project_attachment(original)

    companion = ChatConversationAttachment.objects.filter(conversion_from=original.key)
    if replace_during_index:
        backend.delete_document.assert_called_once_with("stored-document")
        assert not ChatConversationAttachment.objects.filter(pk=original.pk).exists()
        assert not companion.exists()
    else:
        backend.delete_document.assert_not_called()
        original.refresh_from_db()
        assert original.rag_document_id == "stored-document"
        assert original.index_state == AttachmentIndexState.INDEXED
        assert default_storage.open(companion.get().key).read() == b"Parsed original content"


@pytest.mark.parametrize(
    ("content_type", "expected"),
    [
        ("text/plain", True),
        ("text/markdown", True),
        ("application/pdf", True),
        ("application/vnd.openxmlformats-officedocument.wordprocessingml.document", True),
        ("image/png", False),
        ("image/jpeg", False),
        ("image/webp", False),
    ],
)
def test_is_indexable_for_rag(content_type, expected):
    """Indexable for RAG covers every READY non-image content type."""
    attachment = factories.ChatProjectAttachmentFactory.build(
        content_type=content_type,
        upload_state=AttachmentStatus.READY,
    )
    assert is_indexable_for_rag(attachment) is expected


def test_is_indexable_for_rag_skips_pending_attachment():
    """A non-READY attachment is never indexable, regardless of content type."""
    attachment = factories.ChatProjectAttachmentFactory.build(
        content_type="text/plain",
        upload_state=AttachmentStatus.PENDING,
    )
    assert is_indexable_for_rag(attachment) is False


def test_is_indexable_for_rag_skips_companion_markdown():
    """The hidden markdown companion (`conversion_from` set) is not re-indexed."""
    attachment = factories.ChatProjectAttachmentFactory.build(
        content_type="text/markdown",
        upload_state=AttachmentStatus.READY,
        conversion_from="some/source.pdf",
    )
    assert is_indexable_for_rag(attachment) is False


@respx.mock
def test_index_skips_attachment_without_project():
    """Conversation-scoped attachments are silently skipped."""
    attachment = factories.ChatConversationAttachmentFactory(content_type="text/plain")

    index_project_attachment(attachment)

    assert len(respx.calls) == 0


@respx.mock
def test_index_skips_image_attachment(project_text_attachment):
    """Image attachments are skipped: no HTTP call, no collection created."""
    project_text_attachment.content_type = "image/png"
    project_text_attachment.save(update_fields=["content_type"])

    index_project_attachment(project_text_attachment)

    assert len(respx.calls) == 0
    project_text_attachment.project.refresh_from_db()
    assert project_text_attachment.project.collection_id is None


@respx.mock
def test_index_creates_collection_when_project_has_none(project_text_attachment):
    """First indexable file in a fresh project triggers collection creation."""
    create_mock = respx.post("https://albert.api.etalab.gouv.fr/v1/collections").mock(
        return_value=httpx.Response(status.HTTP_200_OK, json={"id": "42"})
    )
    documents_mock = respx.post("https://albert.api.etalab.gouv.fr/v1/documents").mock(
        return_value=httpx.Response(status.HTTP_201_CREATED, json={"id": 1})
    )

    index_project_attachment(project_text_attachment)

    project_text_attachment.project.refresh_from_db()
    project_text_attachment.refresh_from_db()
    assert project_text_attachment.project.collection_id == "42"
    assert project_text_attachment.rag_document_id == "1"
    assert project_text_attachment.index_state == AttachmentIndexState.INDEXED
    assert project_text_attachment.processing_error is None
    assert create_mock.call_count == 1
    assert documents_mock.call_count == 1


@respx.mock
def test_index_reuses_existing_project_collection(project_text_attachment):
    """A project that already has a collection_id is not asked to create another."""
    project_text_attachment.project.collection_id = "999"
    project_text_attachment.project.save(update_fields=["collection_id"])

    create_mock = respx.post("https://albert.api.etalab.gouv.fr/v1/collections").mock(
        return_value=httpx.Response(status.HTTP_200_OK, json={"id": "should-not-be-called"})
    )
    documents_mock = respx.post("https://albert.api.etalab.gouv.fr/v1/documents").mock(
        return_value=httpx.Response(status.HTTP_201_CREATED, json={"id": 1})
    )

    index_project_attachment(project_text_attachment)

    project_text_attachment.project.refresh_from_db()
    assert project_text_attachment.project.collection_id == "999"
    assert create_mock.call_count == 0
    assert documents_mock.call_count == 1


@respx.mock
def test_index_swallows_backend_errors(project_text_attachment, settings, caplog):
    """Backend failures must be logged but never raised."""
    settings.RAG_STORE_RETRY_DELAY_SECONDS = 0  # 500 triggers a retry; don't sleep
    respx.post("https://albert.api.etalab.gouv.fr/v1/collections").mock(
        return_value=httpx.Response(status.HTTP_200_OK, json={"id": "42"})
    )
    respx.post("https://albert.api.etalab.gouv.fr/v1/documents").mock(
        return_value=httpx.Response(status.HTTP_500_INTERNAL_SERVER_ERROR, json={"error": "kaboom"})
    )
    caplog.set_level(logging.ERROR, logger="chat.agent_rag.indexing")

    index_project_attachment(project_text_attachment)

    assert [record.msg["event"] for record in caplog.records] == ["project_attachment_index_failed"]
    project_text_attachment.refresh_from_db()
    assert project_text_attachment.index_state == AttachmentIndexState.FAILED
    assert project_text_attachment.processing_error
    # File stays usable/downloadable despite the indexing failure.
    assert project_text_attachment.upload_state == AttachmentStatus.READY


@respx.mock
def test_index_fails_when_backend_returns_no_document_id(project_text_attachment):
    """A falsy document id must fail (FAILED), not leave the row stuck in INDEXING.

    The INDEXED transition and the idempotency guard both key off
    rag_document_id, so a missing id would otherwise wedge the row in INDEXING.
    """
    respx.post("https://albert.api.etalab.gouv.fr/v1/collections").mock(
        return_value=httpx.Response(status.HTTP_200_OK, json={"id": "42"})
    )
    respx.post("https://albert.api.etalab.gouv.fr/v1/documents").mock(
        return_value=httpx.Response(status.HTTP_201_CREATED, json={"id": ""})
    )

    index_project_attachment(project_text_attachment)

    project_text_attachment.refresh_from_db()
    assert project_text_attachment.index_state == AttachmentIndexState.FAILED
    assert project_text_attachment.processing_error
    assert not project_text_attachment.rag_document_id
    assert project_text_attachment.upload_state == AttachmentStatus.READY


@respx.mock
def test_index_failure_captures_albert_response_body(project_text_attachment, settings, caplog):
    """A failed store keeps the Albert response body (the real reason) in
    `processing_error`, and logs only the attachment id, status and error type:
    neither the body nor the file name reaches the logs."""
    settings.RAG_STORE_RETRY_DELAY_SECONDS = 0  # don't actually sleep between retries
    project_text_attachment.project.collection_id = "999"
    project_text_attachment.project.save(update_fields=["collection_id"])

    respx.post("https://albert.api.etalab.gouv.fr/v1/documents").mock(
        return_value=httpx.Response(
            status.HTTP_500_INTERNAL_SERVER_ERROR,
            json={"detail": "model albert-large is overloaded"},
        )
    )
    caplog.set_level(logging.ERROR, logger="chat.agent_rag.indexing")

    index_project_attachment(project_text_attachment)

    project_text_attachment.refresh_from_db()
    assert project_text_attachment.index_state == AttachmentIndexState.FAILED
    assert "HTTP 500" in project_text_attachment.processing_error
    assert "model albert-large is overloaded" in project_text_attachment.processing_error
    # The log line carries the attachment id, status and error type for triage;
    # the response body can echo document content and file names are user data,
    # so both stay out of the logs (traceback included).
    [record] = caplog.records
    assert record.msg["attachment_id"] == project_text_attachment.pk
    assert record.msg["status_code"] == status.HTTP_500_INTERNAL_SERVER_ERROR
    assert record.msg["error_type"] == "HTTPStatusError"
    assert "error" not in record.msg
    assert "model albert-large is overloaded" not in caplog.text
    assert "hello.txt" not in caplog.text


@respx.mock
def test_index_retries_once_on_transient_store_error(project_text_attachment, settings):
    """A transient 5xx on the store call is retried once, then succeeds."""
    settings.RAG_STORE_RETRY_DELAY_SECONDS = 0  # don't actually sleep in tests
    project_text_attachment.project.collection_id = "999"
    project_text_attachment.project.save(update_fields=["collection_id"])

    # respx returns the side effects in order: first call 503, retry 201.
    respx.post("https://albert.api.etalab.gouv.fr/v1/documents").mock(
        side_effect=[
            httpx.Response(status.HTTP_503_SERVICE_UNAVAILABLE, json={"error": "flaky"}),
            httpx.Response(status.HTTP_201_CREATED, json={"id": 1}),
        ]
    )

    index_project_attachment(project_text_attachment)

    assert len(respx.calls) == 2  # initial attempt + one retry
    project_text_attachment.refresh_from_db()
    assert project_text_attachment.index_state == AttachmentIndexState.INDEXED
    assert project_text_attachment.rag_document_id == "1"
    assert project_text_attachment.processing_error is None


@respx.mock
def test_index_does_not_retry_on_client_error(project_text_attachment):
    """A 4xx store error is permanent for this input: no retry, straight to FAILED."""
    project_text_attachment.project.collection_id = "999"
    project_text_attachment.project.save(update_fields=["collection_id"])

    respx.post("https://albert.api.etalab.gouv.fr/v1/documents").mock(
        return_value=httpx.Response(status.HTTP_400_BAD_REQUEST, json={"error": "bad request"})
    )

    index_project_attachment(project_text_attachment)

    assert len(respx.calls) == 1  # no retry
    project_text_attachment.refresh_from_db()
    assert project_text_attachment.index_state == AttachmentIndexState.FAILED


@respx.mock
def test_index_does_not_retry_on_missing_document_id(project_text_attachment):
    """A 200 with no id means the chunks were stored; retrying would duplicate
    them, so it fails fast to FAILED instead of retrying."""
    project_text_attachment.project.collection_id = "999"
    project_text_attachment.project.save(update_fields=["collection_id"])

    respx.post("https://albert.api.etalab.gouv.fr/v1/documents").mock(
        return_value=httpx.Response(status.HTTP_201_CREATED, json={"id": ""})
    )

    index_project_attachment(project_text_attachment)

    assert len(respx.calls) == 1  # no retry
    project_text_attachment.refresh_from_db()
    assert project_text_attachment.index_state == AttachmentIndexState.FAILED
    assert not project_text_attachment.rag_document_id


@respx.mock
def test_index_is_idempotent_when_already_indexed(project_text_attachment):
    """An attachment that already carries a rag_document_id is not re-parsed."""
    project_text_attachment.rag_document_id = "777"
    project_text_attachment.save(update_fields=["rag_document_id"])

    create_mock = respx.post("https://albert.api.etalab.gouv.fr/v1/collections").mock(
        return_value=httpx.Response(status.HTTP_200_OK, json={"id": "42"})
    )
    documents_mock = respx.post("https://albert.api.etalab.gouv.fr/v1/documents").mock(
        return_value=httpx.Response(status.HTTP_201_CREATED, json={"id": 999})
    )

    index_project_attachment(project_text_attachment)

    # No backend traffic; existing id is preserved.
    assert create_mock.call_count == 0
    assert documents_mock.call_count == 0
    project_text_attachment.refresh_from_db()
    assert project_text_attachment.rag_document_id == "777"
    # The idempotent path reconciles a lagging index_state to INDEXED.
    assert project_text_attachment.index_state == AttachmentIndexState.INDEXED


def test_index_reconcile_clears_stale_processing_error(project_text_attachment):
    """The idempotent reconcile clears an error left by a prior partial failure.

    A prior attempt can store the chunks (rag_document_id set) then fail on a
    later side-effect (e.g. companion S3 save), leaving the row FAILED with a
    processing_error. On retry the chunks already exist, so the row is genuinely
    indexed - it must land INDEXED with the stale error cleared.
    """
    project_text_attachment.rag_document_id = "777"
    project_text_attachment.index_state = AttachmentIndexState.FAILED
    project_text_attachment.processing_error = "companion S3 save failed"
    project_text_attachment.save(
        update_fields=["rag_document_id", "index_state", "processing_error"]
    )

    index_project_attachment(project_text_attachment)

    project_text_attachment.refresh_from_db()
    assert project_text_attachment.index_state == AttachmentIndexState.INDEXED
    assert project_text_attachment.is_indexed is True
    assert project_text_attachment.processing_error is None


@respx.mock
def test_index_creates_markdown_companion_for_non_text_input():
    """Non-text inputs (e.g. PDF) get a hidden markdown companion attachment.

    The companion lives at a distinct S3 key (suffixed with `.md`) so the
    original binary stays intact for direct retrieval and works on storages
    without overwrite semantics. The parsed markdown is exposed for the
    system-prompt listing / summarize tools, mirroring the conversation
    indexing flow.
    """
    saved_name = default_storage.save("project-rag-test.pdf", ContentFile(b"%PDF-1.4 fake bytes"))
    attachment = factories.ChatProjectAttachmentFactory(
        key=saved_name,
        file_name="paper.pdf",
        content_type="application/pdf",
        upload_state=AttachmentStatus.READY,
    )
    companion = None
    try:
        respx.post("https://albert.api.etalab.gouv.fr/v1/ocr").mock(
            return_value=httpx.Response(
                status.HTTP_200_OK, json={"pages": [{"markdown": "# Parsed PDF\n\nbody"}]}
            )
        )
        respx.post("https://albert.api.etalab.gouv.fr/v1/collections").mock(
            return_value=httpx.Response(status.HTTP_200_OK, json={"id": "42"})
        )
        respx.post("https://albert.api.etalab.gouv.fr/v1/documents").mock(
            return_value=httpx.Response(status.HTTP_201_CREATED, json={"id": 1})
        )

        index_project_attachment(attachment)

        companion = ChatConversationAttachment.objects.get(
            project_id=attachment.project_id, conversion_from=attachment.key
        )
        assert companion.file_name == "paper.pdf.md"
        assert companion.content_type == "text/markdown"
        # Companion lives at a distinct S3 key suffixed with `.md` so the
        # original binary stays intact and the row's key matches the actual
        # blob even on storages that do not overwrite same-name uploads.
        assert companion.key != attachment.key
        assert companion.key.endswith(".md")
        assert default_storage.exists(companion.key)
        assert companion.upload_state == AttachmentStatus.READY
    finally:
        default_storage.delete(saved_name)
        if companion is not None:
            default_storage.delete(companion.key)


@respx.mock
def test_index_reconcile_rebuilds_missing_markdown_companion():
    """The idempotent reconcile re-writes a companion a prior run failed to store.

    A prior run stored the RAG chunks (rag_document_id set) then crashed before
    writing the markdown companion. On re-run the reconcile path re-parses (no
    re-store, so no /documents call and no duplicate chunks) and recreates the
    missing companion so summarize / the system-prompt listing work again.
    """
    saved_name = default_storage.save("project-rag-heal.pdf", ContentFile(b"%PDF-1.4 fake bytes"))
    attachment = factories.ChatProjectAttachmentFactory(
        key=saved_name,
        file_name="paper.pdf",
        content_type="application/pdf",
        upload_state=AttachmentStatus.READY,
        rag_document_id="already-stored",
    )
    companion = None
    try:
        parse_mock = respx.post("https://albert.api.etalab.gouv.fr/v1/ocr").mock(
            return_value=httpx.Response(
                status.HTTP_200_OK, json={"pages": [{"markdown": "# Parsed PDF\n\nbody"}]}
            )
        )
        documents_mock = respx.post("https://albert.api.etalab.gouv.fr/v1/documents").mock(
            return_value=httpx.Response(status.HTTP_201_CREATED, json={"id": 1})
        )

        index_project_attachment(attachment)

        # Re-parsed to recover the markdown, but never re-stored the chunks.
        assert parse_mock.call_count == 1
        assert documents_mock.call_count == 0
        companion = ChatConversationAttachment.objects.get(
            project_id=attachment.project_id, conversion_from=attachment.key
        )
        assert companion.file_name == "paper.pdf.md"
        assert companion.content_type == "text/markdown"
        assert companion.key.endswith(".md")
        assert default_storage.exists(companion.key)
    finally:
        default_storage.delete(saved_name)
        if companion is not None:
            default_storage.delete(companion.key)


@respx.mock
def test_index_reconcile_skips_companion_when_present(project_text_attachment):
    """Reconcile does no parse work when the companion already exists.

    A text input never has a companion, so the reconcile path must not re-parse
    it - the common idempotent re-run stays free of backend traffic.
    """
    project_text_attachment.rag_document_id = "already-stored"
    project_text_attachment.save(update_fields=["rag_document_id"])

    parse_mock = respx.post("https://albert.api.etalab.gouv.fr/v1/ocr").mock(
        return_value=httpx.Response(status.HTTP_200_OK, json={"pages": [{"markdown": "unused"}]})
    )

    index_project_attachment(project_text_attachment)

    assert parse_mock.call_count == 0


@respx.mock
def test_index_rejects_zip_bomb_and_marks_failed(settings):
    """A decompression-bomb project attachment is rejected before it is stored.

    The parser's `guard_zip_bomb` fires inside `parse_and_store_document`, so the
    document store HTTP call is never made; `index_project_attachment` catches the
    guard error and records a visible FAILED state while leaving the file usable.
    """
    settings.ATTACHMENT_PARSE_MAX_UNCOMPRESSED_SIZE = 1 * (2**20)  # 1MB

    # A DOCX (ZIP) declaring 4MB of zero-filled content: tiny compressed, well
    # over the 1MB uncompressed cap.
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
        archive.writestr("word/document.xml", b"\x00" * (4 * 2**20))
    saved_name = default_storage.save("project-bomb.docx", ContentFile(buffer.getvalue()))
    attachment = factories.ChatProjectAttachmentFactory(
        key=saved_name,
        file_name="bomb.docx",
        content_type=DOCX_CONTENT_TYPE,
        upload_state=AttachmentStatus.READY,
    )

    respx.post("https://albert.api.etalab.gouv.fr/v1/collections").mock(
        return_value=httpx.Response(status.HTTP_200_OK, json={"id": "42"})
    )
    documents_mock = respx.post("https://albert.api.etalab.gouv.fr/v1/documents").mock(
        return_value=httpx.Response(status.HTTP_201_CREATED, json={"id": 1})
    )

    try:
        index_project_attachment(attachment)

        # Guard fired before the store: no document was persisted in the backend.
        assert documents_mock.call_count == 0
        attachment.refresh_from_db()
        assert attachment.index_state == AttachmentIndexState.FAILED
        assert attachment.processing_error
        assert not attachment.rag_document_id
        # File stays usable/downloadable despite the rejected indexing.
        assert attachment.upload_state == AttachmentStatus.READY
    finally:
        default_storage.delete(saved_name)


@respx.mock
def test_index_does_not_create_companion_for_text_input(project_text_attachment):
    """A text/* input goes straight to the backend - no companion attachment."""
    respx.post("https://albert.api.etalab.gouv.fr/v1/collections").mock(
        return_value=httpx.Response(status.HTTP_200_OK, json={"id": "42"})
    )
    respx.post("https://albert.api.etalab.gouv.fr/v1/documents").mock(
        return_value=httpx.Response(status.HTTP_201_CREATED, json={"id": 1})
    )

    index_project_attachment(project_text_attachment)

    assert not ChatConversationAttachment.objects.filter(
        project_id=project_text_attachment.project_id,
        conversion_from=project_text_attachment.key,
    ).exists()
