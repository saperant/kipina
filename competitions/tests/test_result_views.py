"""District championship (recalculated with only its patrols) and rover results
(picked from the series' own results)."""

import io
from pathlib import Path

import pytest
from django.urls import reverse

from competitions.backup import export_xml
from competitions.cache import bump_data_version
from competitions.importer import import_backup
from competitions.models import Patrol
from competitions.results import available_views, series_results

pytestmark = pytest.mark.django_db
DATA = Path(__file__).resolve().parents[2] / "scoring" / "tests" / "data" / "fixtures"


@pytest.fixture
def kisa_a(user):
    return import_backup(DATA / "kisa_a.xml.gz", name="Kisa A", slug="kisa_a", owner=user).competition


def oranssi(competition):
    series = competition.series.get(name="Oranssi")
    series.competition = competition
    return series


def snapshot(result):
    return [(r.patrol.id, r.placement, r.group, r.tie, r.total, r.cells) for r in result.rows]


def test_district_view_scores_as_if_the_other_districts_did_not_exist(kisa_a):
    series = oranssi(kisa_a)
    numbers = [101, 104, 105, 111, 113]
    Patrol.objects.filter(series=series, number__in=numbers).update(outside_district=True)
    bump_data_version(kisa_a)
    everybody = snapshot(series_results(series))
    in_view = snapshot(series_results(series, "district"))
    assert in_view != everybody  # relative scoring changes without the others
    # the same as deleting the other districts' patrols
    Patrol.objects.filter(series=series, number__in=numbers).delete()
    bump_data_version(kisa_a)
    assert snapshot(series_results(series)) == in_view


def test_rover_view_picks_rows_from_the_series_results(kisa_a):
    series = oranssi(kisa_a)
    numbers = [101, 104, 105, 111, 113]
    Patrol.objects.filter(series=series, number__in=numbers).update(rover=True)
    bump_data_version(kisa_a)
    everybody = series_results(series)
    rovers = series_results(series, "rover")
    expected = [r for r in everybody.rows if r.patrol.number in numbers]
    # the same points as in the series' own results, in the same order
    assert [(r.patrol.id, r.group, r.total, r.cells) for r in rovers.rows] == [
        (r.patrol.id, r.group, r.total, r.cells) for r in expected
    ]
    assert [r.placement for r in rovers.rows] == list(range(1, len(numbers) + 1))
    assert rovers.max_total == everybody.max_total
    # the cached series results are not changed by the pick
    assert snapshot(series_results(series)) == snapshot(everybody)


def test_views_are_offered_only_when_patrols_are_flagged(client, user, kisa_a):
    series = oranssi(kisa_a)
    client.force_login(user)
    url = reverse(
        "competitions:series_results", kwargs={"slug": kisa_a.slug, "series_pk": series.pk}
    )
    hub = reverse("competitions:result_views", kwargs={"slug": kisa_a.slug})
    assert available_views(series) == []
    assert [g["view"] for g in client.get(hub).context["groups"]] == [None]
    assert client.get(url + "?view=rover").context["view"] is None
    Patrol.objects.filter(series=series, number=101).update(rover=True)
    Patrol.objects.filter(series=series, number=102).update(outside_district=True)
    bump_data_version(kisa_a)
    groups = client.get(hub).context["groups"]
    assert [g["view"] for g in groups] == [None, "district", "rover"]
    assert [s.name for s in groups[2]["series"]] == ["Oranssi"]
    page = client.get(url + "?view=rover")
    assert page.context["view"] == "rover"
    assert [row.patrol.number for row in page.context["result"].rows] == [101]
    page = client.get(url + "?view=district")
    numbers = [row.patrol.number for row in page.context["result"].rows]
    assert 102 not in numbers and 101 in numbers
    csv = client.get(
        reverse("competitions:series_csv", kwargs={"slug": kisa_a.slug, "series_pk": series.pk})
        + "?view=rover"
    )
    assert "_rover.csv" in csv["Content-Disposition"]


def test_screens_show_the_view(client, user, kisa_a):
    series = oranssi(kisa_a)
    Patrol.objects.filter(series=series, number=101).update(rover=True)
    bump_data_version(kisa_a)
    client.force_login(user)
    kwargs = {"slug": kisa_a.slug}
    page = client.get(
        reverse("competitions:screen_series", kwargs=kwargs | {"series_pk": series.pk})
        + "?view=rover"
    ).content.decode()
    title = page.split("<title>", 1)[1].split("</title>", 1)[0]
    assert title.count(" – ") == 2  # series – view – competition
    assert "102" not in page.split("<tbody>", 1)[1]
    index = client.get(reverse("competitions:screen_index", kwargs=kwargs)).content.decode()
    assert "all/?view=rover" in index
    every = client.get(reverse("competitions:screen_all", kwargs=kwargs) + "?view=rover")
    assert [s["series"].name for s in every.context["sections"]] == ["Oranssi"]


def test_patrol_form_and_backup_keep_the_flags(client, user, kisa_a):
    series = oranssi(kisa_a)
    patrol = series.patrols.get(number=101)
    client.force_login(user)
    client.post(
        reverse("competitions:patrol_edit", kwargs={"slug": kisa_a.slug, "patrol_pk": patrol.pk}),
        {"number": 101, "name": patrol.name, "rover": "on", "outside_district": "on"},
    )
    patrol.refresh_from_db()
    assert patrol.rover and patrol.outside_district
    stream = io.BytesIO()
    export_xml(kisa_a, stream)
    copy = import_backup(stream.getvalue(), name="Copy", slug="copy", owner=user).competition
    copied = Patrol.objects.get(series__competition=copy, number=101, series__name="Oranssi")
    assert copied.rover and copied.outside_district
    assert not Patrol.objects.filter(series__competition=copy, number=102, rover=True).exists()


def test_result_views_page_links_printing(client, user, kisa_a):
    client.force_login(user)
    home = client.get(reverse("competitions:detail", kwargs={"slug": kisa_a.slug}))
    hub = reverse("competitions:result_views", kwargs={"slug": kisa_a.slug})
    assert hub in home.content.decode()
    page = client.get(hub).content.decode()
    assert "/screen/all/?print=1" in page
    series = oranssi(kisa_a)
    assert f"/screen/{series.pk}/?print=1" in page
    # opened for printing: no reload or rotation that would interrupt the dialog
    screen = client.get(
        reverse("competitions:screen_series", kwargs={"slug": kisa_a.slug, "series_pk": series.pk})
        + "?print=1&rotate=15"
    ).content.decode()
    assert 'http-equiv="refresh"' not in screen and "window.location.href" not in screen
    assert 'id="print-style"' in screen


def test_all_series_one_after_another(client, user, kisa_a):
    client.force_login(user)
    url = reverse("competitions:all_results", kwargs={"slug": kisa_a.slug})
    page = client.get(url)
    assert [s["series"].name for s in page.context["sections"]] == ["Oranssi", "Vihreä"]
    content = page.content.decode()
    assert content.count('class="results"') == 2
    hub = client.get(reverse("competitions:result_views", kwargs={"slug": kisa_a.slug}))
    assert url in hub.content.decode()
    # a view's page has only the series that have it, scored for the view
    Patrol.objects.filter(series__name="Vihreä", series__competition=kisa_a, number=201).update(
        rover=True
    )
    bump_data_version(kisa_a)
    page = client.get(url + "?view=rover")
    assert page.context["view"] == "rover"
    [section] = page.context["sections"]
    assert section["series"].name == "Vihreä"
    assert [row.patrol.number for row in section["result"].rows] == [201]


def test_results_show_the_series_order_not_checkpoint_numbers(client, user, kisa_a):
    from competitions import checkpoints

    series = oranssi(kisa_a)
    # reverse the route: task numbers and checkpoint numbers now differ
    checkpoints.arrange(series, [("task", t.pk) for t in series.tasks.order_by("-number")])
    client.force_login(user)
    kwargs = {"slug": kisa_a.slug, "series_pk": series.pk}
    for name in ("series_tasks", "series_results"):
        content = client.get(reverse(f"competitions:{name}", kwargs=kwargs)).content.decode()
        for checkpoint in kisa_a.checkpoints.all():
            for word in ("checkpoint", "rasti"):
                assert f"{word} {checkpoint.number}<" not in content
    results = client.get(reverse("competitions:series_results", kwargs=kwargs)).content.decode()
    numbers = [f'<small class="task-number">{n}.</small>' for n in range(1, 17)]
    positions = [results.index(n) for n in numbers]
    assert positions == sorted(positions)  # 1., 2., … in column order


def test_pick_marks_ties_only_among_the_picked_rows(kisa_a):
    from types import SimpleNamespace

    from competitions.results import pick
    from scoring.calculate import ResultRow, SeriesResult

    series = oranssi(kisa_a)
    patrols = list(Patrol.objects.filter(series=series).order_by("number")[:4])

    def row(patrol, total, tie):
        return ResultRow(SimpleNamespace(id=patrol.pk), "mukana", 0, tie, total, [])

    result = SeriesResult(series=None, max_total=0)
    result.rows = [row(patrols[0], 10, True), row(patrols[1], 10, True)]
    result.rows += [row(patrols[2], 8, True), row(patrols[3], 8, True)]
    chosen = Patrol.objects.filter(pk__in=[patrols[0].pk, patrols[2].pk, patrols[3].pk])
    picked = pick(result, chosen)
    assert [(r.placement, r.total, r.tie) for r in picked.rows] == [
        (1, 10, False),
        (2, 8, True),
        (3, 8, True),
    ]
