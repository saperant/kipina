"""Rankings (recalculated with only their patrols) and selections (picked
from a ranking's results)."""

import io
from pathlib import Path

import pytest
from django.urls import reverse

from competitions.backup import export_xml
from competitions.cache import bump_data_version
from competitions.importer import import_backup, replace_from_backup
from competitions.models import Patrol, Ranking, Selection
from competitions.results import available_views, find_view, series_results

pytestmark = pytest.mark.django_db
DATA = Path(__file__).resolve().parents[2] / "scoring" / "tests" / "data" / "fixtures"


@pytest.fixture
def kisa_a(user):
    return import_backup(
        DATA / "kisa_a.xml.gz", name="Kisa A", slug="kisa_a", owner=user
    ).competition


def oranssi(competition):
    series = competition.series.get(name="Oranssi")
    series.competition = competition
    return series


def snapshot(result):
    return [(r.patrol.id, r.placement, r.group, r.tie, r.total, r.cells) for r in result.rows]


def ranking_of(competition, name, patrols):
    ranking = Ranking.objects.create(competition=competition, name=name)
    ranking.patrols.set(patrols)
    return ranking


def selection_of(competition, name, patrols, ranking=None):
    selection = Selection.objects.create(competition=competition, ranking=ranking, name=name)
    selection.patrols.set(patrols)
    return selection


def view(competition, obj):
    return find_view(competition, f"{'r' if isinstance(obj, Ranking) else 's'}{obj.pk}")


def test_ranking_scores_as_if_the_other_patrols_did_not_exist(kisa_a):
    series = oranssi(kisa_a)
    others = [101, 104, 105, 111, 113]
    ranking = ranking_of(kisa_a, "LSP", series.patrols.exclude(number__in=others))
    everybody = snapshot(series_results(series))
    in_view = snapshot(series_results(series, view(kisa_a, ranking)))
    assert in_view != everybody  # relative scoring changes without the others
    # the same as deleting the other patrols
    Patrol.objects.filter(series=series, number__in=others).delete()
    bump_data_version(kisa_a)
    assert snapshot(series_results(series)) == in_view


def test_selection_picks_rows_from_the_competition_results(kisa_a):
    series = oranssi(kisa_a)
    numbers = [101, 104, 105, 111, 113]
    rovers = selection_of(kisa_a, "Rovers", series.patrols.filter(number__in=numbers))
    everybody = series_results(series)
    picked = series_results(series, view(kisa_a, rovers))
    # the rows as they are in the series' own results, placements included
    assert snapshot(picked) == [
        row for row in snapshot(everybody) if row[0] in {r.patrol.id for r in picked.rows}
    ]
    assert len(picked.rows) == len(numbers)
    assert [r.placement for r in picked.rows] != list(range(1, len(numbers) + 1))
    assert picked.max_total == everybody.max_total
    # the cached series results are not changed by the pick
    assert snapshot(series_results(series)) == snapshot(everybody)


def test_selection_of_a_ranking_picks_from_the_ranking_results(kisa_a):
    series = oranssi(kisa_a)
    ranking = ranking_of(kisa_a, "LSP", series.patrols.exclude(number__in=[101, 104, 105]))
    rovers = selection_of(
        kisa_a, "Rovers", series.patrols.filter(number__in=[102, 103, 106]), ranking
    )
    ranked = series_results(series, view(kisa_a, ranking))
    picked = series_results(series, view(kisa_a, rovers))
    ids = {r.patrol.id for r in picked.rows}
    assert len(ids) == 3
    assert snapshot(picked) == [row for row in snapshot(ranked) if row[0] in ids]
    assert view(kisa_a, rovers).label == "LSP, Rovers"


def test_views_are_offered_for_the_series_with_patrols_in_them(client, user, kisa_a):
    series = oranssi(kisa_a)
    client.force_login(user)
    url = reverse(
        "competitions:series_results", kwargs={"slug": kisa_a.slug, "series_pk": series.pk}
    )
    hub = reverse("competitions:result_views", kwargs={"slug": kisa_a.slug})
    assert available_views(series) == []
    assert [g["view"] for g in client.get(hub).context["groups"]] == [None]
    rovers = selection_of(kisa_a, "Rovers", series.patrols.filter(number=101))
    assert client.get(url + "?view=x1").context["view"] is None
    ranking = ranking_of(kisa_a, "LSP", series.patrols.exclude(number=102))
    empty = ranking_of(kisa_a, "Empty", [])
    groups = client.get(hub).context["groups"]
    assert [g["view"] and g["view"].label for g in groups] == [None, "Rovers", "LSP"]
    assert [s.name for s in groups[1]["series"]] == ["Oranssi"]
    page = client.get(url)
    assert [v.label for v in page.context["views"]] == ["Rovers", "LSP"]
    page = client.get(url + f"?view=s{rovers.pk}")
    assert page.context["view"].label == "Rovers"
    assert [row.patrol.number for row in page.context["result"].rows] == [101]
    page = client.get(url + f"?view=r{ranking.pk}")
    numbers = [row.patrol.number for row in page.context["result"].rows]
    assert 102 not in numbers and 101 in numbers
    assert client.get(url + f"?view=r{empty.pk}").context["view"] is None
    csv = client.get(
        reverse("competitions:series_csv", kwargs={"slug": kisa_a.slug, "series_pk": series.pk})
        + f"?view=s{rovers.pk}"
    )
    assert "_rovers.csv" in csv["Content-Disposition"]


def test_screens_show_the_view(client, user, kisa_a):
    series = oranssi(kisa_a)
    rovers = selection_of(kisa_a, "Rovers", series.patrols.filter(number=101))
    client.force_login(user)
    kwargs = {"slug": kisa_a.slug}
    page = client.get(
        reverse("competitions:screen_series", kwargs=kwargs | {"series_pk": series.pk})
        + f"?view=s{rovers.pk}"
    ).content.decode()
    title = page.split("<title>", 1)[1].split("</title>", 1)[0]
    assert title.count(" – ") == 2  # series – view – competition
    assert "102" not in page.split("<tbody>", 1)[1]
    index = client.get(reverse("competitions:screen_index", kwargs=kwargs)).content.decode()
    assert f"all/?view=s{rovers.pk}" in index
    every = client.get(reverse("competitions:screen_all", kwargs=kwargs) + f"?view=s{rovers.pk}")
    assert [s["series"].name for s in every.context["sections"]] == ["Oranssi"]


def test_backup_keeps_rankings_and_selections(user, kisa_a):
    series = oranssi(kisa_a)
    ranking = ranking_of(kisa_a, "LSP", series.patrols.filter(number__in=[101, 102]))
    selection_of(kisa_a, "Rovers", series.patrols.filter(number__in=[101, 103]), ranking)
    selection_of(kisa_a, "Rovers", series.patrols.filter(number=103))
    stream = io.BytesIO()
    export_xml(kisa_a, stream)
    copy = import_backup(stream.getvalue(), name="Copy", slug="copy", owner=user).competition

    def members(obj):
        return sorted(obj.patrols.values_list("number", flat=True))

    [copied] = copy.rankings.all()
    assert (copied.name, members(copied)) == ("LSP", [101, 102])
    # (103 was never in the ranking's selection: set() above bypasses the rule)
    assert [(s.label, members(s)) for s in copy.selections.all()] == [
        ("LSP, Rovers", [101]),
        ("Rovers", [103]),
    ]
    # replacing from a backup replaces them too
    replace_from_backup(copy, stream.getvalue())
    assert copy.rankings.count() == 1 and copy.selections.count() == 2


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
    rovers = selection_of(
        kisa_a,
        "Rovers",
        Patrol.objects.filter(series__name="Vihreä", series__competition=kisa_a, number=201),
    )
    page = client.get(url + f"?view=s{rovers.pk}")
    assert page.context["view"].label == "Rovers"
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


def test_cells_are_shown_localised_and_markers_in_the_request_language():
    from decimal import Decimal

    from django.utils import translation

    from competitions.series_views import _csv_value
    from competitions.templatetags.results import cell

    with translation.override("fi"):
        assert "2,4 (?)" in cell("2.4 (?)")
        assert "cell-error" in cell(None)
        finnish = cell("S")
    with translation.override("en"):
        english = cell("S")
    assert finnish != english  # translated per request, not when the module loaded
    assert _csv_value(Decimal("2.5")) == "2,5"
    assert _csv_value("2.4 (?)") == "2,4 (?)"
    assert _csv_value("=HYPERLINK(1)") == "'=HYPERLINK(1)"
    assert _csv_value("H") == "H"


def test_csv_does_not_let_a_patrol_name_run_as_a_formula(client, user, kisa_a):
    series = oranssi(kisa_a)
    patrol = series.patrols.first()
    patrol.name = "=HYPERLINK(1)"
    patrol.save()
    task = series.tasks.first()
    task.max_points = "1.5"
    task.save()
    client.force_login(user)
    csv = client.get(
        reverse("competitions:series_csv", kwargs={"slug": kisa_a.slug, "series_pk": series.pk})
    ).content.decode()
    assert ";'=HYPERLINK(1);" in csv
    assert ";1,5;" in csv
