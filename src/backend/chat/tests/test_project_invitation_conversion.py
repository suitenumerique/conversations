"""Invitations turn into accesses when the invited person's account is created."""

from datetime import timedelta

from django.utils import timezone

import pytest
from freezegun import freeze_time

from core.factories import UserFactory
from core.feature_flags.flags import FeatureToggle

from chat.factories import ChatProjectInvitationFactory
from chat.models import ChatProjectAccess, ChatProjectInvitation

pytestmark = pytest.mark.django_db


def test_new_account_gets_the_invited_roles():
    """Every valid invitation to the email becomes an access with its role, then goes."""
    member_invitation = ChatProjectInvitationFactory(email="bob@example.com", role="member")
    admin_invitation = ChatProjectInvitationFactory(email="bob@example.com", role="admin")
    other = ChatProjectInvitationFactory(email="eve@example.com")

    user = UserFactory(email="Bob@Example.com")

    roles = dict(ChatProjectAccess.objects.filter(user=user).values_list("project_id", "role"))
    assert roles == {
        member_invitation.project_id: "member",
        admin_invitation.project_id: "admin",
    }
    assert list(ChatProjectInvitation.objects.values_list("pk", flat=True)) == [other.pk]


def test_expired_invitation_is_not_converted(settings):
    """An expired invitation gives no access and stays listed for the admins."""
    settings.PROJECT_INVITATION_VALIDITY_DURATION = 3600
    with freeze_time(timezone.now() - timedelta(hours=2)):
        invitation = ChatProjectInvitationFactory(email="bob@example.com")

    user = UserFactory(email="bob@example.com")

    assert ChatProjectAccess.objects.filter(user=user).exists() is False
    assert ChatProjectInvitation.objects.filter(pk=invitation.pk).exists()


def test_existing_account_is_not_converted_on_update():
    """Only account creation converts: later saves of the user do not."""
    user = UserFactory(email="bob@example.com")
    invitation = ChatProjectInvitationFactory(email="bob@example.com")

    user.full_name = "Bob"
    user.save()

    assert ChatProjectAccess.objects.filter(user=user).exists() is False
    assert ChatProjectInvitation.objects.filter(pk=invitation.pk).exists()


def test_new_account_with_another_email_is_not_converted():
    """An invitation only matches its exact email."""
    invitation = ChatProjectInvitationFactory(email="bob@example.com")

    user = UserFactory(email="bob@other.com")

    assert ChatProjectAccess.objects.filter(user=user).exists() is False
    assert ChatProjectInvitation.objects.filter(pk=invitation.pk).exists()


def test_new_account_is_converted_without_the_sharing_flag(feature_flags):
    """The flag is checked on the inviter: an unflagged invitee still joins the project."""
    feature_flags.project_sharing = FeatureToggle.DISABLED
    invitation = ChatProjectInvitationFactory(email="bob@example.com", role="member")

    user = UserFactory(email="bob@example.com")

    assert list(ChatProjectAccess.objects.filter(user=user).values_list("project_id", "role")) == [
        (invitation.project_id, "member")
    ]
