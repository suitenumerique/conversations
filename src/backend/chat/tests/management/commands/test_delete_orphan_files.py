"""Tests for the delete_orphan_files management command."""

from unittest import mock
from uuid import uuid4

from django.core.files.storage import default_storage
from django.core.management import call_command

import pytest

from chat.factories import ChatConversationFactory
from chat.presentation_storage import store_deck
from chat.storage_cleanup import StorageCleanupError

pytestmark = pytest.mark.django_db


def test_delete_orphan_files_counts_then_deletes_only_orphan_folders(capsys):
    """Folders of deleted conversations are counted by default, deleted with --delete."""
    live, deleted = ChatConversationFactory.create_batch(2)
    live_key = store_deck(str(live.pk), b"live deck")
    orphan_key = store_deck(str(deleted.pk), b"orphan deck")
    # The test bucket is shared with the development stack: list these folders only.
    root = ([str(live.pk), str(deleted.pk), "tabular-results"], [])
    deleted.delete()  # Its on_commit cleanup never runs in a test transaction.
    real_listdir = default_storage.listdir

    with mock.patch(
        "chat.management.commands.delete_orphan_files.default_storage.listdir",
        side_effect=lambda path: root if path == "" else real_listdir(path),
    ):
        call_command("delete_orphan_files")
        assert default_storage.exists(orphan_key)
        assert capsys.readouterr().out.startswith("1 orphan folders")

        call_command("delete_orphan_files", "--delete")
    assert not default_storage.exists(orphan_key)
    assert default_storage.exists(live_key)
    assert capsys.readouterr().out == "1 files deleted from 1 orphan folders.\n"
    default_storage.delete(live_key)


def test_delete_orphan_files_reports_folders_it_could_not_delete(capsys):
    """A folder that fails is counted, and the others are still deleted."""
    with (
        mock.patch(
            "chat.management.commands.delete_orphan_files.default_storage.listdir",
            return_value=([str(uuid4()), str(uuid4())], []),
        ),
        mock.patch(
            "chat.management.commands.delete_orphan_files.delete_holder_files",
            side_effect=[StorageCleanupError(1), 2],
        ),
    ):
        call_command("delete_orphan_files", "--delete")

    output = capsys.readouterr()
    assert output.out == "3 files deleted from 2 orphan folders.\n"
    assert output.err.startswith("1 folders not fully deleted")
