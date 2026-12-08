"""Tests for the emails sent when a project is shared."""

import smtplib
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


def _email_failed_lines(json_logs):
    return [line for line in json_logs() if line["event"] == "project_share_email_failed"]


@mock.patch("core.mail.send_mail", side_effect=ConnectionRefusedError("Connection refused"))
def test_access_email_unreachable_server_is_not_raised(_mock_send_mail, json_logs):
    """An unreachable mail server never breaks sharing: the failure is only logged."""
    issuer = UserFactory()
    access = ChatProjectAccessFactory(project=ChatProjectFactory(owner=issuer))

    send_project_access_email(access, issuer)

    [line] = _email_failed_lines(json_logs)
    assert line["access_id"] == str(access.pk)
    assert line["error_type"] == "ConnectionRefusedError"


def test_access_email_refused_recipient_is_not_logged(json_logs):
    """A refused recipient's address is in the exception text, never in the log."""
    issuer = UserFactory()
    access = ChatProjectAccessFactory(project=ChatProjectFactory(owner=issuer))
    email = access.user.email
    refused = smtplib.SMTPRecipientsRefused({email: (550, f"5.1.1 <{email}> unknown".encode())})

    with mock.patch("core.mail.send_mail", side_effect=refused):
        send_project_access_email(access, issuer)

    assert email not in str(json_logs())
    [line] = _email_failed_lines(json_logs)
    assert line["error_type"] == "SMTPRecipientsRefused"
