"""Tests for the emails sent when a project is shared."""

from unittest import mock

import pytest

from core.factories import UserFactory

from chat.emails import send_project_access_email
from chat.factories import ChatProjectAccessFactory, ChatProjectFactory

pytestmark = pytest.mark.django_db


def test_access_email_escapes_the_project_title(mailoutbox):
    """A project title is shown as typed: escaped in html, as is in plain text."""
    issuer = UserFactory(full_name="Ada Owner")
    project = ChatProjectFactory(owner=issuer, title="R&D <notes>")
    access = ChatProjectAccessFactory(project=project, role="member")

    send_project_access_email(access, issuer)

    [email] = mailoutbox
    assert "<strong>R&D <notes></strong>" not in email.alternatives[0][0]
    assert "<strong>R&amp;D &lt;notes&gt;</strong>" in email.alternatives[0][0]
    assert 'gave you the role "member" on the project R&D <notes>.' in email.body


@mock.patch("core.mail.send_mail", side_effect=ConnectionRefusedError("Connection refused"))
def test_access_email_unreachable_server_is_not_raised(_mock_send_mail):
    """An unreachable mail server never breaks sharing: the failure is only logged."""
    issuer = UserFactory()
    access = ChatProjectAccessFactory(project=ChatProjectFactory(owner=issuer))

    with mock.patch("chat.emails.logger") as mock_logger:
        send_project_access_email(access, issuer)

    mock_logger.exception.assert_called_once_with("project_share_email_failed", access_id=access.pk)
