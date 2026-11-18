"""Patrols outside the competition and patrols that dropped out are shown in
groups of their own (the engine ranks them together, like old Kipa)."""

from pathlib import Path

import pytest
from django.urls import reverse
from django.utils import translation
from django.utils.translation import gettext

from competitions.cache import bump_data_version
from competitions.importer import import_backup
from competitions.models import Patrol
from competitions.results import series_results

pytestmark = pytest.mark.django_db
DATA = Path(__file__).resolve().parents[2] / "scoring" / "tests" / "data" / "fixtures"


@pytest.fixture
def kisa_a(user):
    competition = import_backup(
        DATA / "kisa_a.xml.gz", name="Kisa A", slug="kisa_a", owner=user
    ).competition
    series = competition.series.get(name="Oranssi")
    series.competition = competition
    patrols = list(series.patrols.order_by("number"))
    Patrol.objects.filter(series=series).update(dropped_out_from=None, outside_from=None)
    Patrol.objects.filter(pk__in=[patrols[0].pk, patrols[2].pk]).update(outside_from=1)
    Patrol.objects.filter(pk__in=[patrols[1].pk, patrols[3].pk]).update(dropped_out_from=3)
    Patrol.objects.filter(pk=patrols[4].pk).update(outside_from=1, dropped_out_from=3)
    bump_data_version(competition)
    return competition, series, patrols


def test_dropped_out_and_outside_are_separate_groups(kisa_a):
    _competition, series, patrols = kisa_a
    rows = series_results(series).rows
    groups = [row.group for row in rows]
    competing = len(patrols) - 5
    assert groups == ["mukana"] * competing + ["ulkona"] * 2 + ["keskeyttanyt"] * 3
    outside = {row.patrol.id for row in rows if row.group == "ulkona"}
    assert outside == {patrols[0].pk, patrols[2].pk}
    # Placements continue without gaps; each group is ordered by points.
    assert [row.placement for row in rows] == list(range(1, len(rows) + 1))
    for group in ("ulkona", "keskeyttanyt"):
        totals = [row.total for row in rows if row.group == group]
        assert totals == sorted(totals, reverse=True)


def test_ties_are_marked_only_within_a_group(kisa_a):
    _competition, series, patrols = kisa_a
    rows = series_results(series).rows
    for i, row in enumerate(rows):
        same = [
            other
            for other in rows[max(i - 1, 0) : i + 2]
            if other is not row and other.group == row.group
        ]
        assert row.tie == any(other.total == row.total for other in same)


def test_pages_screens_and_csv_show_both_groups(client, user, kisa_a):
    competition, series, _patrols = kisa_a
    client.force_login(user)
    kwargs = {"slug": competition.slug, "series_pk": series.pk}
    pages = [
        reverse(f"competitions:{name}", kwargs=kwargs)
        for name in ("series_results", "screen_series", "series_csv")
    ] + [reverse("competitions:all_results", kwargs={"slug": competition.slug})]
    for url in pages:
        response = client.get(url)
        text = response.content.decode("utf-8-sig")
        with translation.override(response.headers["Content-Language"]):
            outside, dropped = gettext("Outside the competition"), gettext("Dropped out")
        assert outside in text, url
        assert text.index(outside) < text.index(dropped), url
