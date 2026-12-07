import pytest
from django.contrib.auth import get_user_model
from django.db import IntegrityError
from django.urls import reverse

pytestmark = pytest.mark.django_db
User = get_user_model()

SIGNUP = {
    "username": "bob",
    "first_name": "Bob",
    "last_name": "Builder",
    "email": "",
    "password1": "a-Long-pass-phrase-1",
    "password2": "a-Long-pass-phrase-1",
}


def test_open_signup_creates_user_and_logs_in(client, settings):
    settings.SIGNUP_MODE = "open"
    response = client.post(reverse("accounts:signup"), SIGNUP)
    assert response.status_code == 302
    user = User.objects.get(username="bob")
    assert user.email == ""
    assert client.session["_auth_user_id"] == str(user.pk)


def test_signup_is_hidden_in_invite_mode(client, settings):
    settings.SIGNUP_MODE = "invite"
    assert client.get(reverse("accounts:signup")).status_code == 404
    assert client.post(reverse("accounts:signup"), SIGNUP).status_code == 404
    assert not User.objects.exists()


def test_signup_rejects_duplicate_email_case_insensitively(client, settings, user):
    settings.SIGNUP_MODE = "open"
    response = client.post(reverse("accounts:signup"), {**SIGNUP, "email": "ALICE@example.com"})
    assert response.status_code == 200
    assert "email" in response.context["form"].errors
    assert not User.objects.filter(username="bob").exists()


def test_email_uniqueness_is_enforced_by_database(make_user):
    make_user("a", email="Same@Example.com")
    with pytest.raises(IntegrityError):
        make_user("b", email="same@example.com")


def test_many_users_without_email_are_allowed(make_user):
    make_user("a")
    make_user("b")
    assert User.objects.filter(email="").count() == 2


@pytest.mark.parametrize("login", ["alice", "alice@example.com", "ALICE@EXAMPLE.COM"])
def test_login_with_username_or_email(client, user, login):
    response = client.post(
        reverse("accounts:login"), {"username": login, "password": "pw-For-tests-123"}
    )
    assert response.status_code == 302
    assert client.session["_auth_user_id"] == str(user.pk)


def test_login_with_wrong_password_fails(client, user):
    response = client.post(reverse("accounts:login"), {"username": "alice", "password": "nope"})
    assert response.status_code == 200
    assert "_auth_user_id" not in client.session


def test_inactive_user_cannot_log_in(client, user):
    user.is_active = False
    user.save()
    client.post(reverse("accounts:login"), {"username": "alice", "password": "pw-For-tests-123"})
    assert "_auth_user_id" not in client.session


def test_logout_requires_post(client, user):
    client.force_login(user)
    assert client.get(reverse("accounts:logout")).status_code == 405
    client.post(reverse("accounts:logout"))
    assert "_auth_user_id" not in client.session


def test_profile_update(client, user):
    client.force_login(user)
    response = client.post(
        reverse("accounts:profile"),
        {"first_name": "Alice", "last_name": "Liddell", "email": "new@example.com"},
    )
    assert response.status_code == 302
    user.refresh_from_db()
    assert (user.first_name, user.email) == ("Alice", "new@example.com")


def test_profile_rejects_email_of_another_user(client, user, make_user):
    make_user("other", email="taken@example.com")
    client.force_login(user)
    response = client.post(
        reverse("accounts:profile"),
        {"first_name": "", "last_name": "", "email": "Taken@example.com"},
    )
    assert response.status_code == 200
    assert "email" in response.context["form"].errors


def test_can_create_competitions_depends_on_signup_mode(settings, user):
    settings.SIGNUP_MODE = "open"
    assert user.can_create_competitions
    settings.SIGNUP_MODE = "invite"
    assert not User.objects.get(pk=user.pk).can_create_competitions


def test_password_reset_without_email_explains_alternative(client, settings):
    settings.EMAIL_ENABLED = False
    response = client.get(reverse("accounts:password_reset"))
    assert response.status_code == 200
    assert "accounts/password_reset_unavailable.html" in [t.name for t in response.templates]


def test_password_reset_sends_mail(client, settings, user, mailoutbox):
    settings.EMAIL_ENABLED = True
    response = client.post(reverse("accounts:password_reset"), {"email": "ALICE@example.com"})
    assert response.status_code == 302
    assert len(mailoutbox) == 1
    assert "/accounts/password/reset/" in mailoutbox[0].body


def test_healthz(client):
    response = client.get("/healthz")
    assert response.status_code == 200
    assert response.content == b"ok"


def test_healthz_ignores_allowed_hosts(client, settings):
    settings.ALLOWED_HOSTS = ["kipina.example.org"]
    assert client.get("/healthz", HTTP_HOST="127.0.0.1:8000").status_code == 200
    assert client.get("/", HTTP_HOST="127.0.0.1:8000").status_code == 400


def test_username_cannot_contain_at(client, settings):
    settings.SIGNUP_MODE = "open"
    response = client.post(reverse("accounts:signup"), SIGNUP | {"username": "vic@example.com"})
    assert response.status_code == 200
    assert "username" in response.context["form"].errors
    assert not User.objects.exists()


def test_login_with_email_prefers_the_user_with_that_email(client, make_user):
    make_user("vic@example.com", password="other-Pass-123")
    real = make_user("vic", email="vic@example.com", password="real-Pass-123")
    client.post(
        reverse("accounts:login"), {"username": "vic@example.com", "password": "real-Pass-123"}
    )
    assert client.session["_auth_user_id"] == str(real.pk)
