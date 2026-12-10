"""Tests for the deletion of the files stored under a conversation or a project."""

import logging
from unittest import mock

from django.core.files.base import ContentFile
from django.core.files.storage import default_storage

import pytest
from botocore.exceptions import ClientError

from chat.factories import ChatConversationFactory, ChatProjectAttachmentFactory
from chat.presentation_storage import store_deck
from chat.storage_cleanup import delete_holder_files

pytestmark = pytest.mark.django_db

S3_ERROR = ClientError({"Error": {"Code": "InternalError"}}, "S3")


def test_deleting_a_user_deletes_the_files_of_their_conversations_and_projects(
    django_capture_on_commit_callbacks,
):
    """A cascade (as from the admin) skips the API views but still cleans storage up."""
    conversation = ChatConversationFactory()
    project_attachment = ChatProjectAttachmentFactory(
        project__owner=conversation.owner, file_name="a.txt"
    )
    keys = [
        store_deck(str(conversation.pk), b"deck"),
        default_storage.save(project_attachment.key, ContentFile(b"project attachment")),
    ]

    with django_capture_on_commit_callbacks(execute=True):
        conversation.owner.delete()

    assert not any(default_storage.exists(key) for key in keys)


@pytest.mark.parametrize(
    ("failing", "event"),
    [("listdir", "holder_files_listing_failed"), ("delete", "s3_object_delete_failed")],
)
def test_a_storage_failure_is_logged_not_raised(failing, event, caplog):
    """Cleanup runs after the delete is committed: a storage error can only be logged."""
    conversation = ChatConversationFactory()
    key = store_deck(str(conversation.pk), b"deck")
    caplog.set_level(logging.ERROR, logger="chat.storage_cleanup")

    with mock.patch(f"chat.storage_cleanup.default_storage.{failing}", side_effect=S3_ERROR):
        assert delete_holder_files(conversation.pk) == 0

    assert [r.msg["event"] for r in caplog.records] == [event]
    default_storage.delete(key)
