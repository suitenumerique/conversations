"""Tests for the Docs sub-pages import models."""

from uuid import uuid4

from django.contrib import admin
from django.contrib.admin.sites import AdminSite
from django.db import IntegrityError
from django.test import RequestFactory

import pytest

from core.factories import UserFactory

from chat.admin import DocsImportAdmin, DocsImportItemInline
from chat.factories import (
    ChatConversationAttachmentFactory,
    DocsImportFactory,
    DocsImportItemFactory,
)
from chat.models import (
    FAILED_ITEM_STATES,
    LOADING_ITEM_STATES,
    TERMINAL_ITEM_STATES,
    ChatConversation,
    DocsImport,
    DocsImportItem,
)

pytestmark = pytest.mark.django_db


def test_import_defaults():
    """A new import starts as an empty proposal on its conversation."""
    docs_import = DocsImportFactory()

    assert docs_import.status == DocsImport.Status.PROPOSED
    assert docs_import.selection == []
    assert list(docs_import.conversation.docs_imports.all()) == [docs_import]


def test_add_items_ignores_a_page_already_in_the_import():
    """Reaching a page twice keeps the first item; the database still refuses duplicates."""
    item = DocsImportItemFactory(title="First", position=0)
    docs_import = item.docs_import
    other_id = uuid4()

    # A generator, as a crawl would produce: add_items must read it once.
    items = DocsImportItem.objects.add_items(
        docs_import,
        (
            new_item
            for new_item in [
                DocsImportItem(
                    docs_document_id=item.docs_document_id, title="Again", depth=1, position=5
                ),
                DocsImportItem(docs_document_id=other_id, title="New", depth=1, position=6),
                DocsImportItem(docs_document_id=other_id, title="New again", depth=2, position=7),
            ]
        ),
    )

    assert [(i.docs_document_id, i.title) for i in items] == [
        (item.docs_document_id, "First"),
        (other_id, "New"),
    ]
    assert docs_import.items.count() == 2
    with pytest.raises(IntegrityError):
        DocsImportItem.objects.bulk_create(
            [
                DocsImportItem(
                    docs_import=docs_import, docs_document_id=other_id, depth=1, position=8
                )
            ]
        )


def test_same_page_allowed_in_two_imports():
    """The same Docs page can be reached by two imports of a conversation."""
    item = DocsImportItemFactory()
    other_import = DocsImportFactory(conversation=item.docs_import.conversation)

    DocsImportItemFactory(docs_import=other_import, docs_document_id=item.docs_document_id)

    assert DocsImportItem.objects.filter(docs_document_id=item.docs_document_id).count() == 2


def test_items_ordered_by_position():
    """Items come back in BFS order."""
    docs_import = DocsImportFactory()
    second = DocsImportItemFactory(docs_import=docs_import, position=2)
    first = DocsImportItemFactory(docs_import=docs_import, position=1)

    assert list(docs_import.items.all()) == [first, second]


def test_deleting_conversation_cascades_imports():
    """Deleting a conversation removes its imports and their items."""
    item = DocsImportItemFactory()
    conversation = item.docs_import.conversation

    ChatConversation.objects.filter(pk=conversation.pk).delete()

    assert not DocsImport.objects.exists()
    assert not DocsImportItem.objects.exists()


def test_attachment_delete_nulls_item_attachment():
    """Deleting a snapshot keeps the item, which no longer points to it."""
    item = DocsImportItemFactory()
    attachment = ChatConversationAttachmentFactory(
        conversation=item.docs_import.conversation,
        docs_document_id=item.docs_document_id,
    )
    item.attachment = attachment
    item.save()

    attachment.delete()
    item.refresh_from_db()

    assert item.attachment is None


def test_terminal_states():
    """Only these states end an item's processing."""
    assert TERMINAL_ITEM_STATES == {
        "ready",
        "failed_unavailable",
        "failed_unauthenticated",
        "forbidden",
        "not_found",
        "too_large",
        "empty",
        "skipped",
    }


def test_loading_and_failed_states():
    """Loading and failed groups match the counts the API exposes."""
    assert LOADING_ITEM_STATES == {"proposed", "selected", "fetching", "indexing"}
    assert FAILED_ITEM_STATES == {"failed_unavailable", "failed_unauthenticated"}
    assert LOADING_ITEM_STATES | TERMINAL_ITEM_STATES == set(DocsImportItem.ItemState.values)
    assert not LOADING_ITEM_STATES & TERMINAL_ITEM_STATES


def test_import_admin_is_read_only():
    """The admin shows imports without letting anyone bypass the state machine."""
    request = RequestFactory().get("/")
    request.user = UserFactory(is_staff=True, is_superuser=True)
    docs_import = DocsImportFactory()

    import_admin = admin.site._registry[DocsImport]  # pylint: disable=protected-access
    inline = DocsImportItemInline(DocsImport, AdminSite())

    assert isinstance(import_admin, DocsImportAdmin)
    assert not import_admin.has_add_permission(request)
    assert not import_admin.has_change_permission(request, docs_import)
    assert not import_admin.has_delete_permission(request, docs_import)
    assert not inline.has_add_permission(request, docs_import)
    assert not inline.has_change_permission(request, docs_import)
    assert not inline.has_delete_permission(request, docs_import)
