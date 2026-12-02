"""Verify that a delayed rename cannot restore a deleted project or chat."""

from concurrent.futures import ThreadPoolExecutor
from threading import Event
from unittest.mock import patch

from django.db import connections

import pytest
from rest_framework import status
from rest_framework.test import APIClient

from chat.factories import ChatConversationFactory, ChatProjectFactory
from chat.serializers import ChatConversationSerializer
from chat.views.projects import ChatProjectViewSet

pytestmark = pytest.mark.django_db(transaction=True)


@pytest.mark.parametrize(
    "factory,endpoint,update_boundary",
    [
        (ChatProjectFactory, "projects", (ChatProjectViewSet, "perform_update")),
        (ChatConversationFactory, "chats", (ChatConversationSerializer, "update")),
    ],
    ids=["project", "conversation"],
)
@pytest.mark.parametrize("delete_before_update", [False, True])
def test_rename_respects_concurrent_deletion(
    api_client, factory, endpoint, update_boundary, delete_before_update
):
    """Let the owner complete DELETE after PATCH loads the row but before it writes."""
    item = factory(title="Original title")
    api_client.force_login(item.owner)
    rename_client = APIClient()
    rename_client.force_login(item.owner)
    url = f"/api/v1.0/{endpoint}/{item.pk}/"
    update_loaded = Event()
    deletion_finished = Event()
    handler, method = update_boundary
    original = getattr(handler, method)

    def wait_for_delete(*args, **kwargs):
        if delete_before_update:
            update_loaded.set()
            assert deletion_finished.wait(timeout=10)
        return original(*args, **kwargs)

    def rename():
        try:
            return rename_client.patch(url, {"title": "New title"}, format="json")
        finally:
            connections.close_all()

    with (
        patch.object(handler, method, autospec=True, side_effect=wait_for_delete),
        ThreadPoolExecutor(max_workers=1) as pool,
    ):
        result = pool.submit(rename)
        if delete_before_update:
            try:
                assert update_loaded.wait(timeout=10)
                assert api_client.delete(url).status_code == status.HTTP_204_NO_CONTENT
                assert api_client.get(url).status_code == status.HTTP_404_NOT_FOUND
            finally:
                deletion_finished.set()
        rename_response = result.result(timeout=10)

    final = api_client.get(url)
    if delete_before_update:
        assert rename_response.status_code == status.HTTP_404_NOT_FOUND
        assert final.status_code == status.HTTP_404_NOT_FOUND
    else:
        assert rename_response.status_code == status.HTTP_200_OK
        assert final.status_code == status.HTTP_200_OK
        assert final.json()["title"] == "New title"
