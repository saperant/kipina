"""Password guessing is limited per account and per client address."""

import pytest
from django.core.cache import cache
from django.test import override_settings
from django.urls import reverse

from accounts import throttle
from competitions.models import AccessCode

pytestmark = pytest.mark.django_db
PASSWORD = "pw-For-tests-123"


@pytest.fixture(autouse=True)
def _clear():
    cache.clear()
    yield
    cache.clear()


def login(client, username, password, url=None, **extra):
    return client.post(
        url or reverse("accounts:login"), {"username": username, "password": password}, **extra
    )


def test_account_is_locked_after_failed_logins(client, user):
    for _ in range(throttle.ACCOUNT_LIMIT):
        assert login(client, user.username, "wrong").status_code == 200
    # even the right password is refused now, without checking it
    response = login(client, user.username, PASSWORD)
    assert response.status_code == 429
    assert "_auth_user_id" not in client.session
    # another account from the same address can still log in
    other = type(user).objects.create_user("bob", password=PASSWORD)
    assert login(client, other.username, PASSWORD).status_code == 302


def test_account_name_is_matched_without_case(client, user):
    for _ in range(throttle.ACCOUNT_LIMIT):
        login(client, user.username.upper(), "wrong")
    assert login(client, user.username, PASSWORD).status_code == 429


def test_success_clears_the_account_count(client, user):
    for _ in range(throttle.ACCOUNT_LIMIT - 1):
        login(client, user.username, "wrong")
    assert login(client, user.username, PASSWORD).status_code == 302
    client.logout()
    for _ in range(throttle.ACCOUNT_LIMIT - 1):
        login(client, user.username, "wrong")
    assert login(client, user.username, PASSWORD).status_code == 302


def test_address_is_locked_after_many_accounts(client, user):
    for n in range(throttle.ADDRESS_LIMIT):
        login(client, f"guess{n}", "wrong")
    assert login(client, user.username, PASSWORD).status_code == 429


def test_admin_login_is_limited_too(client, user):
    url = reverse("admin:login")
    for _ in range(throttle.ACCOUNT_LIMIT):
        assert login(client, user.username, "wrong", url=url).status_code == 200
    assert login(client, user.username, PASSWORD, url=url).status_code == 429


@override_settings(SECURE_PROXY_SSL_HEADER=("HTTP_X_FORWARDED_PROTO", "https"))
def test_behind_a_proxy_the_forwarded_address_counts(client, user):
    for n in range(throttle.ADDRESS_LIMIT):
        login(client, f"guess{n}", "wrong", HTTP_X_FORWARDED_FOR="203.0.113.5")
    assert login(client, "x", "wrong", HTTP_X_FORWARDED_FOR="203.0.113.5").status_code == 429
    # a client can't dodge by sending its own X-Forwarded-For: the proxy's entry is last
    blocked = login(client, "x", "wrong", HTTP_X_FORWARDED_FOR="1.2.3.4, 203.0.113.5")
    assert blocked.status_code == 429
    assert login(client, "x", "wrong", HTTP_X_FORWARDED_FOR="198.51.100.7").status_code == 200


def test_access_code_guessing_is_limited(client, competition):
    access_code, code = AccessCode.create(competition=competition, label="Rasti 1")
    url = reverse("competitions:redeem_code")
    for _ in range(throttle.ADDRESS_LIMIT):
        assert client.post(url, {"code": "AAAA-BBBB-CCCC"}).status_code == 200
    assert client.post(url, {"code": code}).status_code == 429
