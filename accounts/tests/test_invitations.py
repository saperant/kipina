from datetime import timedelta

import pytest
from django.contrib.auth import get_user_model
from django.urls import reverse
from django.utils import timezone

from accounts.models import Invitation
from competitions.models import Membership, Role

pytestmark = pytest.mark.django_db
User = get_user_model()

NEW_ACCOUNT = {
    "username": "carol",
    "first_name": "Carol",
    "last_name": "",
    "password1": "a-Long-pass-phrase-1",
    "password2": "a-Long-pass-phrase-1",
}


@pytest.fixture
def staff(make_user):
    return make_user("staff", is_staff=True)


def test_site_invitations_page_is_for_staff_only(client, user):
    client.force_login(user)
    response = client.get(reverse("accounts:site_invitations"))
    assert response.status_code == 302
    assert "/admin/login/" in response.url


def test_staff_invites_by_email(client, settings, staff, mailoutbox):
    settings.EMAIL_ENABLED = True
    client.force_login(staff)
    response = client.post(
        reverse("accounts:site_invitations"),
        {"email": "carol@example.com", "can_create_competitions": "on"},
    )
    assert response.status_code == 200
    invitation = Invitation.objects.get()
    assert invitation.can_create_competitions
    assert invitation.invited_by == staff
    url = response.context["created"]["url"]
    assert len(mailoutbox) == 1
    assert url in mailoutbox[0].body
    # Only the hash is stored.
    token = url.rstrip("/").rsplit("/", 1)[1]
    assert token not in invitation.token_hash


def test_invitation_link_is_shown_when_email_is_off(client, settings, staff, mailoutbox):
    settings.EMAIL_ENABLED = False
    client.force_login(staff)
    response = client.post(reverse("accounts:site_invitations"), {"email": "carol@example.com"})
    created = response.context["created"]
    assert not created["emailed"]
    assert created["url"] in response.content.decode()
    assert mailoutbox == []


def test_invitation_signup_creates_account_with_permissions(client, settings, staff):
    settings.SIGNUP_MODE = "invite"
    invitation, token = Invitation.create(
        email="carol@example.com", invited_by=staff, can_create_competitions=True
    )
    url = reverse("accounts:invitation", kwargs={"token": token})
    assert client.get(url).status_code == 200

    response = client.post(url, NEW_ACCOUNT)
    assert response.status_code == 302
    carol = User.objects.get(username="carol")
    assert carol.email == "carol@example.com"
    assert carol.can_create_competitions
    invitation.refresh_from_db()
    assert invitation.accepted_by == carol
    assert client.session["_auth_user_id"] == str(carol.pk)

    # A used link does not work again.
    client.logout()
    assert client.get(url).status_code == 404


def test_invitation_for_competition_adds_membership(client, competition):
    invitation, token = Invitation.create(
        email="carol@example.com",
        invited_by=None,
        competition=competition,
        role=Role.JUDGE,
    )
    response = client.post(reverse("accounts:invitation", kwargs={"token": token}), NEW_ACCOUNT)
    assert response.url == competition.get_absolute_url()
    membership = Membership.objects.get(user__username="carol")
    assert (membership.competition, membership.role) == (competition, Role.JUDGE)


def test_logged_in_user_accepts_invitation(client, user, competition):
    _, token = Invitation.create(
        email="whatever@example.com", invited_by=None, competition=competition, role=Role.VIEWER
    )
    client.force_login(user)
    url = reverse("accounts:invitation", kwargs={"token": token})
    assert "accounts/invitation_accept.html" in [t.name for t in client.get(url).templates]
    client.post(url)
    assert Membership.objects.get(user=user).role == Role.VIEWER


def test_invitation_never_downgrades_membership(client, member, competition):
    organiser = member(Role.ORGANISER)
    _, token = Invitation.create(
        email="x@example.com", invited_by=None, competition=competition, role=Role.VIEWER
    )
    client.force_login(organiser)
    client.post(reverse("accounts:invitation", kwargs={"token": token}))
    assert Membership.objects.get(user=organiser).role == Role.ORGANISER


@pytest.mark.parametrize(
    "change",
    [
        {"expires_at": timezone.now() - timedelta(seconds=1)},
        {"revoked_at": timezone.now()},
    ],
)
def test_expired_or_revoked_invitation_is_invalid(client, change):
    invitation, token = Invitation.create(email="carol@example.com", invited_by=None)
    Invitation.objects.filter(pk=invitation.pk).update(**change)
    url = reverse("accounts:invitation", kwargs={"token": token})
    assert client.get(url).status_code == 404
    assert client.post(url, NEW_ACCOUNT).status_code == 404
    assert not User.objects.filter(username="carol").exists()


def test_unknown_token_is_invalid(client):
    assert client.get(reverse("accounts:invitation", kwargs={"token": "nope"})).status_code == 404


def test_invitation_signup_fails_if_email_was_taken_meanwhile(client, make_user):
    _, token = Invitation.create(email="carol@example.com", invited_by=None)
    make_user("early", email="Carol@example.com")
    response = client.post(reverse("accounts:invitation", kwargs={"token": token}), NEW_ACCOUNT)
    assert response.status_code == 200
    assert not User.objects.filter(username="carol").exists()


def test_staff_revokes_site_invitation(client, staff):
    invitation, _ = Invitation.create(email="carol@example.com", invited_by=staff)
    client.force_login(staff)
    client.post(reverse("accounts:revoke_site_invitation", kwargs={"pk": invitation.pk}))
    invitation.refresh_from_db()
    assert invitation.revoked_at is not None
