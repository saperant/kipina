"""A patrol that did not arrive (``Patrol.absent``): marked on the competition
definition page, kept, but left out of entry, results and checks as if it
didn't exist, so it affects nobody's points; the mark can be removed."""

import io
from pathlib import Path

import pytest
from django.urls import reverse

from competitions import checking
from competitions.backup import export_xml
from competitions.cache import bump_data_version
from competitions.importer import import_backup, replace_from_backup
from competitions.models import EntryMode, InputValue, Patrol, Ranking
from competitions.progress import competition_progress
from competitions.ranking_views import save_memberships
from competitions.results import competition_views, scoring_model, series_results
from scoring import golden

pytestmark = pytest.mark.django_db
DATA = Path(__file__).resolve().parents[2] / "scoring" / "tests" / "data" / "fixtures"


@pytest.fixture
def kisa_a(user):
    competition = import_backup(
        DATA / "kisa_a.xml.gz", name="Kisa A", slug="kisa_a", owner=user
    ).competition
    series = competition.series.get(name="Oranssi")
    series.competition = competition
    # Patrol 118's results change most of the other patrols' points.
    return competition, series, series.patrols.get(number=118)


def mark(patrol, absent=True):
    Patrol.all_objects.filter(pk=patrol.pk).update(absent=absent)
    bump_data_version(patrol.series.competition)


def totals(series):
    return {row.patrol.id: row.total for row in series_results(series).rows}


def settings_url(competition):
    return reverse("competitions:settings", kwargs={"slug": competition.slug})


def status_data(series, absent=()):
    """The posted patrol table of ``series``, with the patrols ``absent`` ticked."""
    patrols = list(Patrol.all_objects.filter(series=series))
    prefix = f"p{series.pk}"
    data = {
        "section": "patrols",
        "series": series.pk,
        f"{prefix}-TOTAL_FORMS": len(patrols),
        f"{prefix}-INITIAL_FORMS": len(patrols),
    }
    for i, patrol in enumerate(patrols):
        data[f"{prefix}-{i}-id"] = patrol.pk
        data[f"{prefix}-{i}-outside_from"] = patrol.outside_from or ""
        data[f"{prefix}-{i}-dropped_out_from"] = patrol.dropped_out_from or ""
        if patrol in absent:
            data[f"{prefix}-{i}-absent"] = "on"
    return data


def test_absent_patrol_scores_as_if_deleted(kisa_a):
    competition, series, patrol = kisa_a
    before = totals(series)
    mark(patrol)
    absent = totals(series)
    assert patrol.pk not in absent
    changed = [pk for pk in absent if absent[pk] != before[pk]]
    assert changed  # its results no longer count in the others' points
    assert patrol.pk not in {p.id for s in scoring_model(competition).series for p in s.patrols}
    assert InputValue.objects.filter(patrol=patrol).exists()  # but nothing was deleted
    mark(patrol, absent=False)
    assert totals(series) == before  # and the mark can be removed
    Patrol.objects.filter(pk=patrol.pk).delete()
    bump_data_version(competition)
    assert totals(series) == absent


def test_marking_on_the_definition_page(client, user, kisa_a):
    competition, series, patrol = kisa_a
    client.force_login(user)
    response = client.post(settings_url(competition), status_data(series, absent=[patrol]))
    assert response.status_code == 302
    patrol.refresh_from_db()
    assert patrol.absent
    page = client.get(settings_url(competition)).content.decode()
    assert f'name="p{series.pk}-' in page and 'class="patrol-absent"' in page
    # still listed, so the tick can be removed
    client.post(settings_url(competition), status_data(series))
    patrol.refresh_from_db()
    assert not patrol.absent


def test_absent_patrol_is_not_on_the_entry_page(client, user, kisa_a):
    competition, series, patrol = kisa_a
    task = series.tasks.first()
    mark(patrol)
    client.force_login(user)
    url = reverse("competitions:task_entry", kwargs={"slug": competition.slug, "task_pk": task.pk})
    page = client.get(url)
    patrols = {row["patrol"].pk for row in page.context["grid"]}
    assert patrol.pk not in patrols and len(patrols) == series.patrols.count()
    definition = task.subtasks.first().inputs.first()
    cell = reverse(
        "competitions:save_cell",
        kwargs={
            "slug": competition.slug,
            "task_pk": task.pk,
            "patrol_pk": patrol.pk,
            "definition_pk": definition.pk,
        },
    )
    key = f"{patrol.pk}-{definition.pk}"
    assert client.post(cell, {f"c-{key}": "1", f"o-{key}": ""}).status_code == 404


def test_absent_patrol_is_not_waited_for_in_progress(kisa_a):
    competition, series, patrol = kisa_a
    task = series.tasks.first()
    InputValue.objects.filter(patrol__series=series, definition__subtask__task=task).exclude(
        patrol=patrol
    ).update(verification="1")
    InputValue.objects.filter(patrol=patrol).delete()

    def progress():
        found = competition_progress(competition)
        return next(t for s in found for t in s.tasks if t.task.pk == task.pk)

    before = progress()
    assert before.entered < before.required
    mark(patrol)
    after = progress()
    assert after.required == after.entered
    assert after.required < before.required


def test_absent_patrol_does_not_keep_a_task_unchecked(kisa_a):
    competition, series, patrol = kisa_a
    task = series.tasks.first()
    values = InputValue.objects.filter(definition__subtask__task=task)
    for value in values:
        value.verification = value.value
        value.save()
    values.filter(patrol=patrol).update(verification="")
    competition.entry_mode = EntryMode.DOUBLE
    competition.save()
    checking.resync(competition)
    task.refresh_from_db()
    assert not task.verified
    patrol.absent = True
    patrol.save()  # as on the definition page: resyncs
    task.refresh_from_db()
    assert task.verified


def test_new_patrol_number_skips_absent_patrols(client, user, kisa_a):
    competition, series, _patrol = kisa_a
    top = series.patrols.order_by("-number").first()
    mark(top)
    client.force_login(user)
    url = reverse(
        "competitions:patrol_create", kwargs={"slug": competition.slug, "series_pk": series.pk}
    )
    assert client.get(url).context["form"].initial["number"] == top.number + 1
    response = client.post(url, {"number": top.number, "name": "Sama numero"})
    assert response.status_code == 200
    assert "number" in response.context["form"].errors


def test_patrol_pages_show_absent_patrol(client, user, kisa_a):
    competition, series, patrol = kisa_a
    mark(patrol)
    client.force_login(user)
    listing = client.get(
        reverse(
            "competitions:series_patrols", kwargs={"slug": competition.slug, "series_pk": series.pk}
        )
    )
    assert patrol in listing.context["patrols"]
    assert "Ei saapunut" in listing.content.decode()
    detail = client.get(
        reverse(
            "competitions:patrol_detail", kwargs={"slug": competition.slug, "patrol_pk": patrol.pk}
        )
    )
    assert detail.status_code == 200 and "Ei saapunut" in detail.content.decode()
    edit = reverse(
        "competitions:patrol_edit", kwargs={"slug": competition.slug, "patrol_pk": patrol.pk}
    )
    assert client.get(edit).status_code == 200


def test_absent_patrol_stays_in_its_rankings(kisa_a):
    competition, series, patrol = kisa_a
    ranking = Ranking.objects.create(competition=competition, name="Piiri")
    others = list(series.patrols.exclude(pk=patrol.pk)[:2])
    ranking.patrols.set([patrol, *others])
    mark(patrol)
    view = next(v for v in competition_views(competition) if v.ranking == ranking.pk)
    assert {row.patrol.id for row in series_results(series, view).rows} == {p.pk for p in others}
    shown = [p.pk for p in series.patrols.all()]  # the matrix leaves it out
    save_memberships(competition, shown, {f"r{ranking.pk}": {others[0].pk}})
    assert set(Ranking.patrols.through.objects.values_list("patrol_id", flat=True)) == {
        patrol.pk,
        others[0].pk,
    }


def test_backup_keeps_the_mark(user, kisa_a):
    competition, series, patrol = kisa_a
    ranking = Ranking.objects.create(competition=competition, name="Piiri")
    ranking.patrols.set([patrol])
    mark(patrol)
    buffer = io.BytesIO()
    export_xml(competition, buffer)
    data = buffer.getvalue()
    assert b"kipina.eisaapunut" in data
    copy = import_backup(data, name="Copy", slug="copy", owner=user).competition
    restored = Patrol.all_objects.get(series__competition=copy, number=patrol.number)
    assert restored.absent
    assert set(
        copy.rankings.get()
        .patrols.through.objects.filter(ranking__competition=copy)
        .values_list("patrol_id", flat=True)
    ) == {restored.pk}
    assert golden.snapshot(scoring_model(copy)) == golden.snapshot(scoring_model(competition))
    report = replace_from_backup(competition, data)
    assert Patrol.all_objects.get(series__competition=report.competition, number=118).absent
