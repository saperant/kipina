from pathlib import Path

import pytest
from django.core.management import call_command
from django.urls import reverse
from django.utils.text import slugify

from competitions.importer import import_backup
from competitions.models import AccessCode, InputValue, Ranking, Role, Selection, SubTask, Task
from competitions.progress import competition_progress

pytestmark = pytest.mark.django_db

DATA = Path(__file__).resolve().parents[2] / "scoring" / "tests" / "data" / "fixtures"


@pytest.fixture
def imported(user):
    return import_backup(
        DATA / "kisa_a.xml.gz", name="Kisa A", slug="kisa_a", owner=user
    ).competition


def url(name, competition, **kwargs):
    return reverse(f"competitions:{name}", kwargs={"slug": competition.slug, **kwargs})


def test_results_table_links_patrols_and_tasks(client, user, imported):
    client.force_login(user)
    series = imported.series.first()
    content = client.get(url("series_results", imported, series_pk=series.pk)).content.decode()
    patrol = series.patrols.first()
    task = series.tasks.first()
    assert url("patrol_detail", imported, patrol_pk=patrol.pk) in content
    assert url("task_entry", imported, task_pk=task.pk) in content


def test_viewers_get_no_entry_links(client, imported, make_user):
    viewer = make_user("viewer")
    imported.memberships.create(user=viewer, role=Role.VIEWER)
    client.force_login(viewer)
    series = imported.series.first()
    content = client.get(url("series_results", imported, series_pk=series.pk)).content.decode()
    assert url("task_entry", imported, task_pk=series.tasks.first().pk) not in content
    assert url("patrol_detail", imported, patrol_pk=series.patrols.first().pk) in content


def test_patrol_page_shows_points_and_inputs(client, user, imported):
    client.force_login(user)
    value = InputValue.objects.filter(patrol__series__competition=imported).first()
    patrol = value.patrol
    response = client.get(url("patrol_detail", imported, patrol_pk=patrol.pk))
    assert response.status_code == 200
    assert response.context["row"].patrol.id == patrol.pk
    assert response.context["show_inputs"]
    assert any(i["value"] for item in response.context["items"] for i in item["inputs"])


def test_patrol_page_hides_inputs_from_viewers(client, imported, make_user):
    viewer = make_user("viewer")
    imported.memberships.create(user=viewer, role=Role.VIEWER)
    client.force_login(viewer)
    patrol = imported.series.first().patrols.first()
    response = client.get(url("patrol_detail", imported, patrol_pk=patrol.pk))
    assert response.status_code == 200
    assert not response.context["show_inputs"]


def test_patrol_of_other_competition_is_404(client, user, imported, competition, member):
    client.force_login(user)
    patrol = imported.series.first().patrols.first()
    competition.results_public = True
    competition.save()
    assert client.get(url("patrol_detail", competition, patrol_pk=patrol.pk)).status_code == 404


def test_screen_series_is_standalone_and_refreshes(client, user, imported):
    client.force_login(user)
    series = imported.series.first()
    response = client.get(url("screen_series", imported, series_pk=series.pk))
    content = response.content.decode()
    assert response.status_code == 200
    assert '<meta http-equiv="refresh" content="60">' in content
    assert "site-header" not in content  # no menus
    assert "/static/" not in content  # self-contained
    assert series.patrols.first().name in content
    content = client.get(
        url("screen_series", imported, series_pk=series.pk) + "?refresh=0"
    ).content.decode()
    assert "http-equiv" not in content


def test_screen_rotation_cycles_through_series(client, user, imported):
    client.force_login(user)
    all_series = list(imported.series.all())
    response = client.get(url("screen_rotate", imported) + "?every=20&theme=dark")
    assert response.status_code == 302
    assert response.url == f"../{all_series[0].pk}/?theme=dark&rotate=20"
    last = all_series[-1]
    response = client.get(url("screen_series", imported, series_pk=last.pk) + "?rotate=20")
    content = response.content.decode()
    assert f"../{all_series[0].pk}/?rotate=20" in content  # wraps around
    assert "url=../" in content  # works without JavaScript too


def test_screens_need_view_permission(client, imported, make_user):
    series = imported.series.first()
    target = url("screen_series", imported, series_pk=series.pk)
    assert client.get(target).status_code == 302
    imported.results_public = True
    imported.save()
    assert client.get(target).status_code == 200
    assert client.get(url("screen_index", imported)).status_code == 200


def test_export_screens_writes_static_pages(imported, tmp_path):
    call_command("export_screens", imported.slug, str(tmp_path), "--refresh", "30")
    index = (tmp_path / "index.html").read_text()
    for series in imported.series.all():
        pages = list(tmp_path.glob("*/index.html"))
        assert any(series.name in p.read_text() for p in pages)
    first = pages[0].parent.name
    assert f'href="{first}/"' in index
    assert 'content="30"' in pages[0].read_text()


def test_export_screens_writes_rankings_and_selections(imported, tmp_path):
    first, second = imported.series.all()[:2]
    ranking = Ranking.objects.create(competition=imported, name=first.name)  # like a series
    ranking.patrols.set(first.patrols.all()[:3])
    picked = ranking.patrols.all()[:1]
    rovers = Selection.objects.create(competition=imported, ranking=ranking, name="Vaeltajat")
    rovers.patrols.set(picked)
    call_command("export_screens", imported.slug, str(tmp_path))

    series_dir = tmp_path / slugify(first.name)
    ranking_dir = tmp_path / f"{slugify(first.name)}-r{ranking.pk}"
    selection_dir = tmp_path / slugify(rovers.label)
    page = (ranking_dir / series_dir.name / "index.html").read_text()
    assert f"{first.name} – {ranking.name}" in page
    # the series' own page is not overwritten by the ranking named like it
    title = (series_dir / "index.html").read_text().split("<title>")[1].split("<")[0]
    assert title.count(" – ") == 1
    page = (selection_dir / series_dir.name / "index.html").read_text()
    assert rovers.label in page and picked[0].name in page
    # only the series that have patrols in the view
    assert not (ranking_dir / slugify(second.name)).exists()
    index = (tmp_path / "index.html").read_text()
    assert f'href="{ranking_dir.name}/{series_dir.name}/"' in index
    assert f'href="{selection_dir.name}/{series_dir.name}/"' in index
    assert "?view=" not in index  # static pages: no live links


def test_live_screen_index_lists_the_views(client, user, imported):
    series = imported.series.first()
    rovers = Selection.objects.create(competition=imported, name="Vaeltajat")
    rovers.patrols.set(series.patrols.all()[:1])
    client.force_login(user)
    index = client.get(
        reverse("competitions:screen_index", kwargs={"slug": imported.slug})
    ).content.decode()
    assert f'href="{series.pk}/?view=s{rovers.pk}"' in index
    assert f'href="rotate/?view=s{rovers.pk}"' in index


def test_progress_counts_entries(imported):
    progress = competition_progress(imported, with_errors=True)
    assert progress
    for series in progress:
        for task in series.tasks:
            assert 0 <= task.entered <= task.required
            assert task.status in {"not-started", "partial", "entered", "checked", "error"}
        assert 0 <= series.percent <= 100


def test_progress_ignores_tasks_after_dropping_out(imported):
    series = imported.series.first()
    patrol = series.patrols.first()
    task = series.tasks.order_by("number").last()
    before = next(
        t for s in competition_progress(imported) for t in s.tasks if t.task.pk == task.pk
    )
    patrol.dropped_out_from = task.number
    patrol.save()
    after = next(t for s in competition_progress(imported) for t in s.tasks if t.task.pk == task.pk)
    inputs = sum(st.inputs.count() for st in task.subtasks.all())
    assert after.required == before.required - inputs


def test_progress_page(client, user, imported, make_user):
    target = url("progress", imported)
    client.force_login(user)
    response = client.get(target)
    assert response.status_code == 200
    assert 'hx-trigger="every 30s"' in response.content.decode()
    partial = client.get(target, headers={"HX-Request": "true"})
    assert "<html" not in partial.content.decode()
    viewer = make_user("viewer")
    imported.memberships.create(user=viewer, role=Role.VIEWER)
    client.force_login(viewer)
    assert client.get(target).status_code == 403


def test_progress_links_only_enterable_tasks(client, imported):
    tasks = list(imported.series.first().tasks.all())
    code_obj, code = AccessCode.create(competition=imported, label="Rasti")
    code_obj.tasks.set([tasks[0]])
    client.post(reverse("competitions:redeem_code"), {"code": code})
    content = client.get(url("progress", imported)).content.decode()
    assert url("task_entry", imported, task_pk=tasks[0].pk) in content
    assert url("task_entry", imported, task_pk=tasks[1].pk) not in content


def test_all_series_on_one_page_for_printing(client, user, imported):
    client.force_login(user)
    response = client.get(url("screen_all", imported))
    content = response.content.decode()
    assert response.status_code == 200
    for series in imported.series.all():
        assert series.name in content
    assert '<style media="print" id="print-style">' in content
    assert content.count('<section class="series">') == imported.series.count()


def test_screens_follow_the_chosen_theme(client, user, imported):
    client.force_login(user)
    series = imported.series.first()
    content = client.get(url("screen_series", imported, series_pk=series.pk)).content.decode()
    assert "kipina-theme" in content  # the theme chosen in the app applies
    content = client.get(
        url("screen_series", imported, series_pk=series.pk) + "?theme=dark"
    ).content.decode()
    assert 'data-theme="dark"' in content
    assert "kipina-theme" not in content  # an explicit theme wins


def test_series_csv(client, user, imported):
    import csv
    import io

    client.force_login(user)
    series = imported.series.first()
    response = client.get(url("series_csv", imported, series_pk=series.pk))
    assert response.status_code == 200
    assert response["Content-Type"].startswith("text/csv")
    assert "attachment" in response["Content-Disposition"]
    text = response.content.decode("utf-8")
    assert text.startswith("﻿")
    rows = list(csv.reader(io.StringIO(text[1:]), delimiter=";"))
    assert rows[0] == [imported.name, "", series.name]
    first = series_first_row(series)
    data = next(r for r in rows if len(r) > 3 and r[2] == str(first.patrol.number))
    assert data[4] == str(first.total).replace(".", ",")


def series_first_row(series):
    from competitions.results import series_results

    return series_results(series).rows[0]


def test_instructions_links_on_screens(client, user, imported):
    series = imported.series.first()
    task = series.tasks.first()
    task.instructions_url = "https://example.org/rasti1"
    task.save()
    client.force_login(user)
    content = client.get(url("screen_series", imported, series_pk=series.pk)).content.decode()
    assert 'href="https://example.org/rasti1"' in content


def test_print_repeats_series_header_and_numbers_pages(client, user, imported):
    client.force_login(user)
    series = imported.series.first()
    content = client.get(url("screen_series", imported, series_pk=series.pk)).content.decode()
    assert '<tr class="print-head">' in content  # inside <thead>: repeated on every page
    assert "counter(page)" in content
    for box in ("top-left", "top-center", "top-right", "bottom-center"):  # no browser header
        assert f'@{box} {{ content: ""; }}' in content


def test_css_string_escapes_everything_html_would():
    from competitions.templatetags.results import css_string

    assert css_string("Kisa \"A\" & <b> 'x' \\") == (
        "Kisa \\22 A\\22  \\26  \\3c b\\3e  \\27 x\\27  \\5c "
    )


def test_series_tasks_page_highlights_formulas(client, user, imported):
    client.force_login(user)
    series = imported.series.first()
    content = client.get(url("series_tasks", imported, series_pk=series.pk)).content.decode()
    assert "js/formula.js" in content
    subtask = SubTask.objects.filter(task__series=series, parameters__isnull=False).first()
    names = " ".join(p.name for p in subtask.parameters.all())
    assert f'data-parameters="{names} "' in content


def test_only_web_links_are_shown_as_task_links(client, user, imported):
    """A javascript: link (e.g. from an old database) is never a link."""
    series = imported.series.first()
    first, second = series.tasks.all()[:2]
    Task.objects.filter(pk=first.pk).update(instructions_url="javascript:alert(1)")
    Task.objects.filter(pk=second.pk).update(instructions_url="https://example.org/rasti.pdf")
    client.force_login(user)
    content = client.get(url("screen_series", imported, series_pk=series.pk)).content.decode()
    assert "javascript:" not in content
    assert 'href="https://example.org/rasti.pdf"' in content
