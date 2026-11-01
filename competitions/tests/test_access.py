from datetime import timedelta

import pytest
from django.contrib.auth.models import AnonymousUser
from django.test import RequestFactory
from django.urls import reverse
from django.utils import timezone

from competitions.access import SESSION_KEY, Perm, get_access, visible_competitions
from competitions.models import AccessCode, Competition, Role

pytestmark = pytest.mark.django_db


def make_request(user=None, code_ids=()):
    request = RequestFactory().get("/")
    request.user = user or AnonymousUser()
    request.session = {SESSION_KEY: list(code_ids)} if code_ids else {}
    return request


@pytest.mark.parametrize(
    ("role", "allowed"),
    [
        (Role.OWNER, set(Perm)),
        (
            Role.ORGANISER,
            {Perm.VIEW_RESULTS, Perm.ENTER_RESULTS, Perm.EDIT_SETUP, Perm.MANAGE_ACCESS},
        ),
        (Role.JUDGE, {Perm.VIEW_RESULTS, Perm.ENTER_RESULTS}),
        (Role.VIEWER, {Perm.VIEW_RESULTS}),
    ],
)
def test_role_permissions(competition, member, role, allowed):
    access = get_access(make_request(member(role)), competition)
    assert access.role == role
    assert {p for p in Perm if access.can(p)} == allowed


def test_anonymous_has_no_access_to_private_competition(competition):
    access = get_access(make_request(), competition)
    assert access.role is None
    assert not access.can(Perm.VIEW_RESULTS)


def test_public_results_give_everyone_viewer_access(competition):
    competition.results_public = True
    competition.save()
    assert get_access(make_request(), competition).role == Role.VIEWER


def test_superuser_is_owner_everywhere(competition, make_user):
    admin = make_user("root", is_superuser=True, is_staff=True)
    assert get_access(make_request(admin), competition).role == Role.OWNER


def test_strongest_role_wins(competition, member):
    viewer = member(Role.VIEWER)
    code, _ = AccessCode.create(competition=competition, label="Rasti 3", role=Role.JUDGE)
    assert get_access(make_request(viewer, [code.pk]), competition).role == Role.JUDGE


def test_access_code_only_works_for_its_competition(competition):
    other = Competition.objects.create(name="Other", slug="other")
    code, _ = AccessCode.create(competition=other, label="x")
    assert get_access(make_request(code_ids=[code.pk]), competition).role is None


def test_revoked_or_expired_code_gives_no_access(competition):
    revoked, _ = AccessCode.create(competition=competition, label="a", revoked_at=timezone.now())
    expired, _ = AccessCode.create(
        competition=competition, label="b", expires_at=timezone.now() - timedelta(minutes=1)
    )
    assert get_access(make_request(code_ids=[revoked.pk, expired.pk]), competition).role is None


def test_organiser_may_assign_only_lower_roles(competition, member):
    access = get_access(make_request(member(Role.ORGANISER)), competition)
    assert access.assignable_roles == [Role.JUDGE, Role.VIEWER]
    assert not access.can_assign(Role.OWNER)


def test_visible_competitions(competition, member, make_user):
    public = Competition.objects.create(name="Public", slug="public", results_public=True)
    Competition.objects.create(name="Hidden", slug="hidden")
    assert set(visible_competitions(make_request())) == {public}
    assert set(visible_competitions(make_request(member(Role.JUDGE)))) == {public, competition}
    admin = make_user("root", is_superuser=True)
    assert visible_competitions(make_request(admin)).count() == 3


def test_view_redirects_anonymous_and_forbids_outsiders(client, competition, user):
    url = reverse("competitions:detail", kwargs={"slug": competition.slug})
    response = client.get(url)
    assert response.status_code == 302
    assert reverse("accounts:login") in response.url
    client.force_login(user)
    assert client.get(url).status_code == 403
