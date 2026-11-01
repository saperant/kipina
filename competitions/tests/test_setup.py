from pathlib import Path

import pytest
from django.urls import reverse

from competitions.importer import import_backup
from competitions.models import InputValue, Membership, Patrol, Role, Series
from competitions.results import series_results

pytestmark = pytest.mark.django_db
DATA = Path(__file__).resolve().parents[2] / "scoring" / "tests" / "data" / "fixtures"


@pytest.fixture
def imported(user):
    return import_backup(DATA / "tasapisteet.xml.gz", name="T", slug="t", owner=user).competition


def url(name, competition, **kwargs):
    return reverse(f"competitions:{name}", kwargs={"slug": competition.slug, **kwargs})


def test_create_series_and_patrols(client, user, competition):
    Membership.objects.create(competition=competition, user=user, role=Role.ORGANISER)
    client.force_login(user)
    response = client.post(url("series_create", competition), {"name": "Sudenpennut"})
    series = Series.objects.get(name="Sudenpennut")
    assert response.url == url("series_patrols", competition, series_pk=series.pk)
    page = client.get(url("patrol_create", competition, series_pk=series.pk))
    assert page.context["form"].initial["number"] == 1
    client.post(
        url("patrol_create", competition, series_pk=series.pk),
        {"number": 1, "name": "Ketut", "add_another": "1"},
    )
    response = client.post(
        url("patrol_create", competition, series_pk=series.pk), {"number": 1, "name": "Karhut"}
    )
    assert "number" in response.context["form"].errors
    assert list(series.patrols.values_list("name", flat=True)) == ["Ketut"]


def test_tie_break_choices_are_task_positions(client, user, imported):
    client.force_login(user)
    series = imported.series.get(name="tiukka")
    page = client.get(url("series_edit", imported, series_pk=series.pk))
    choices = page.context["form"].fields["tie_break_1"].choices
    assert [c[0] for c in choices] == ["", *range(1, series.tasks.count() + 1)]
    client.post(
        url("series_edit", imported, series_pk=series.pk), {"name": "tiukka", "tie_break_1": "2"}
    )
    series.refresh_from_db()
    assert (series.tie_break_1, series.tie_break_2) == (2, None)


def test_editing_patrol_status_changes_results(client, user, imported):
    client.force_login(user)
    series = imported.series.first()
    patrol = series.patrols.first()
    client.post(
        url("patrol_edit", imported, patrol_pk=patrol.pk),
        {"number": patrol.number, "name": patrol.name, "outside_from": 1},
    )
    imported.refresh_from_db()
    series.competition = imported
    rows = {row.patrol.id: row for row in series_results(series).rows}
    assert rows[patrol.pk].group == "ulkona"


def test_delete_patrol_and_series(client, user, imported):
    client.force_login(user)
    series = imported.series.first()
    patrol = series.patrols.first()
    assert InputValue.objects.filter(patrol=patrol).exists()
    assert client.get(url("patrol_delete", imported, patrol_pk=patrol.pk)).status_code == 200
    client.post(url("patrol_delete", imported, patrol_pk=patrol.pk))
    assert not Patrol.objects.filter(pk=patrol.pk).exists()
    assert not InputValue.objects.filter(patrol_id=patrol.pk).exists()
    client.post(url("series_delete", imported, series_pk=series.pk))
    assert not Series.objects.filter(pk=series.pk).exists()


def test_judge_cannot_edit_setup(client, imported, make_user):
    judge = make_user("judge")
    Membership.objects.create(competition=imported, user=judge, role=Role.JUDGE)
    client.force_login(judge)
    series = imported.series.first()
    assert client.get(url("series_edit", imported, series_pk=series.pk)).status_code == 403
    assert client.post(url("series_create", imported), {"name": "x"}).status_code == 403
    patrol = series.patrols.first()
    assert client.post(url("patrol_delete", imported, patrol_pk=patrol.pk)).status_code == 403


def test_patrol_of_other_competition_is_404(client, user, imported, competition):
    client.force_login(user)
    Membership.objects.create(competition=competition, user=user, role=Role.OWNER)
    patrol = imported.series.first().patrols.first()
    assert client.get(url("patrol_edit", competition, patrol_pk=patrol.pk)).status_code == 404
