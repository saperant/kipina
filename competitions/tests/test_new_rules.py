"""The "new rules" difference report page."""

from pathlib import Path

import pytest
from django.urls import reverse

from competitions.importer import import_backup
from competitions.models import Membership, Role
from competitions.results import series_results, split_out
from competitions.rules_views import RULES, series_comparison
from scoring.rules import Rules

pytestmark = pytest.mark.django_db
DATA = Path(__file__).resolve().parents[2] / "scoring" / "tests" / "data" / "fixtures"


@pytest.fixture
def over_max(user):
    return import_backup(
        DATA / "max_pisteet_ylitetty.xml.gz", name="Max", slug="max", owner=user
    ).competition


def test_every_rule_switch_is_explained():
    assert list(RULES) == Rules.switches()


def test_comparison_uses_the_shown_legacy_results(over_max):
    series = over_max.series.get()
    series.competition = over_max
    comparison = series_comparison(series)
    assert comparison.changed
    assert comparison.causes == {"over_max_capped": 2}
    shown = series_results(series)
    assert [(r.patrol.id, r.total) for r in comparison.legacy.rows] == [
        (r.patrol.id, r.total) for r in shown.rows
    ]


def test_split_out_keeps_new_rules_groups(over_max):
    series = over_max.series.get()
    series.competition = over_max
    new = series_comparison(series).new
    assert split_out(new) is new


def test_page_for_organisers(client, user, over_max):
    client.force_login(user)
    url = reverse("competitions:new_rules", kwargs={"slug": over_max.slug})
    response = client.get(url)
    assert response.status_code == 200
    text = response.content.decode()
    assert "Uudet säännöt: erot" in text  # Finnish is the default
    assert "R4" in text
    views = client.get(reverse("competitions:result_views", kwargs={"slug": over_max.slug}))
    assert url in views.content.decode()


def test_page_needs_setup_permission(client, make_user, over_max):
    viewer = make_user("viewer")
    Membership.objects.create(competition=over_max, user=viewer, role=Role.VIEWER)
    client.force_login(viewer)
    url = reverse("competitions:new_rules", kwargs={"slug": over_max.slug})
    assert client.get(url).status_code == 403
    views = client.get(reverse("competitions:result_views", kwargs={"slug": over_max.slug}))
    assert url not in views.content.decode()
