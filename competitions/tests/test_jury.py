from decimal import Decimal
from pathlib import Path

import pytest
from django.urls import reverse

from competitions.entry import InvalidValue
from competitions.importer import import_backup
from competitions.jury_views import normalise
from competitions.models import JuryOverride, Role
from competitions.results import series_results

pytestmark = pytest.mark.django_db

DATA = Path(__file__).resolve().parents[2] / "scoring" / "tests" / "data" / "fixtures"


@pytest.fixture
def kisa_a(user):
    competition = import_backup(
        DATA / "kisa_a.xml.gz", name="Kisa A", slug="kisa_a", owner=user
    ).competition
    JuryOverride.objects.all().delete()  # start without the fixture's own decisions
    return competition


def save(client, competition, patrol, task, points):
    url = reverse(
        "competitions:save_jury",
        kwargs={"slug": competition.slug, "patrol_pk": patrol.pk, "task_pk": task.pk},
    )
    return client.post(url, {"points": points})


def row_of(series, patrol):
    series.competition.refresh_from_db(fields=["data_version"])
    return next(r for r in series_results(series).rows if r.patrol.id == patrol.pk)


def test_normalise():
    assert normalise(" 4,5 ") == "4.5"
    assert normalise("hyl.") == "hyl."
    assert normalise("h") == "h"
    assert normalise("") == ""
    for text in ("NaN", "inf", "1e40", "1e999999"):
        with pytest.raises(InvalidValue):
            normalise(text)


@pytest.mark.parametrize("points", ["NaN", "1e28", "1e999999999"])
def test_jury_value_that_is_not_a_usable_number_is_refused(client, user, kisa_a, points):
    """These were saved, and then the jury page failed on every load."""
    series = kisa_a.series.first()
    patrol = series.patrols.first()
    task = series.tasks.first()
    client.force_login(user)
    response = save(client, kisa_a, patrol, task, points)
    assert response.status_code == 200
    assert "cell-invalid" in response.content.decode()
    assert not JuryOverride.objects.exists()
    page = client.get(
        reverse("competitions:series_jury", kwargs={"slug": kisa_a.slug, "series_pk": series.pk})
    )
    assert page.status_code == 200


def test_jury_page_and_override(client, user, kisa_a):
    series = kisa_a.series.first()
    series.competition = kisa_a
    patrol = series.patrols.first()
    task = series.tasks.first()
    client.force_login(user)
    page = client.get(
        reverse("competitions:series_jury", kwargs={"slug": kisa_a.slug, "series_pk": series.pk})
    )
    assert page.status_code == 200
    assert "data-autosave-status" in page.content.decode()
    before = row_of(series, patrol)
    response = save(client, kisa_a, patrol, task, "0,5")
    assert f'id="jury-total-{patrol.pk}"' in response.content.decode()
    assert JuryOverride.objects.get().points == "0.5"
    after = row_of(series, patrol)
    assert after.cells[0] == Decimal("0.5")
    assert after.total != before.total or before.cells[0] == Decimal("0.5")
    save(client, kisa_a, patrol, task, "hyl.")
    assert row_of(series, patrol).cells[0] == "hyl."
    save(client, kisa_a, patrol, task, "")
    assert not JuryOverride.objects.exists()
    assert row_of(series, patrol).cells == before.cells


def test_judges_cannot_use_the_jury_tool(client, kisa_a, make_user):
    judge = make_user("judge")
    kisa_a.memberships.create(user=judge, role=Role.JUDGE)
    series = kisa_a.series.first()
    client.force_login(judge)
    response = save(client, kisa_a, series.patrols.first(), series.tasks.first(), "1")
    assert response.status_code == 403
    assert not JuryOverride.objects.exists()


def test_task_of_another_series_is_404(client, user, kisa_a):
    first, second = list(kisa_a.series.all())[:2]
    client.force_login(user)
    response = save(client, kisa_a, first.patrols.first(), second.tasks.first(), "1")
    assert response.status_code == 404


def test_response_shows_the_new_total(client, user, kisa_a):
    series = kisa_a.series.first()
    series.competition = kisa_a
    patrol = series.patrols.first()
    task = series.tasks.first()
    client.force_login(user)
    series_results(series)  # warm the cache
    content = save(client, kisa_a, patrol, task, "100").content.decode()
    total = row_of(series, patrol).total
    assert str(total).replace(".", ",") in content
