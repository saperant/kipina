import pytest
from django.urls import reverse

from competitions.models import Competition, Role

pytestmark = pytest.mark.django_db


def labels(client, **params):
    data = client.get(reverse("competitions:jump"), params).json()
    return {(t["group"], t["label"]): t["url"] for t in data["targets"]}


def test_anonymous_sees_public_competitions_and_help(client, competition):
    Competition.objects.create(name="Public", slug="public", results_public=True)
    targets = labels(client)
    names = {label for _, label in targets}
    assert "Public" in names
    assert competition.name not in names
    assert any(url == "/help/keyboard/" for url in targets.values())


def test_competition_pages_follow_permissions(client, competition, member):
    client.force_login(member(Role.JUDGE))
    judge_urls = set(labels(client, competition=competition.slug).values())
    assert competition.get_absolute_url() in judge_urls
    assert f"/c/{competition.slug}/members/" not in judge_urls

    client.force_login(competition.created_by)
    owner_urls = set(labels(client, competition=competition.slug).values())
    assert {f"/c/{competition.slug}/members/", f"/c/{competition.slug}/settings/"} <= owner_urls


def test_no_competition_pages_without_access(client, competition):
    urls = set(labels(client, competition=competition.slug).values())
    assert competition.get_absolute_url() not in urls
