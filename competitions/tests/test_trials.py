from decimal import Decimal
from pathlib import Path

import pytest
from django.urls import reverse
from django.utils import translation

from competitions import trials
from competitions.importer import import_backup
from competitions.models import Role, Task, TrialExpectation, TrialPatrol, TrialValue
from competitions.results import series_results

from .test_tasks import without_checkpoints

pytestmark = pytest.mark.django_db

DATA = Path(__file__).resolve().parents[2] / "scoring" / "tests" / "data" / "fixtures"


@pytest.fixture
def kisa_a(user):
    return without_checkpoints(
        import_backup(DATA / "kisa_a.xml.gz", name="Kisa A", slug="kisa_a", owner=user).competition
    )


@pytest.fixture
def median_task(kisa_a):
    """A time task whose zero point is 1.5 × the patrols' median."""
    for task in Task.objects.filter(series__competition=kisa_a).prefetch_related(
        "subtasks__parameters", "subtasks__inputs"
    ):
        subtasks = list(task.subtasks.all())
        if len(subtasks) == 1 and subtasks[0].kind == "ka":
            params = {p.name: p.value for p in subtasks[0].parameters.all()}
            if params.get("tapa") == "med" and params.get("parhaan_haku") == "min":
                return task
    pytest.fail("no suitable task in the fixture")


def url(name, competition, **kwargs):
    return reverse(f"competitions:{name}", kwargs={"slug": competition.slug, **kwargs})


def save(client, competition, task, patrol, value):
    definition = task.subtasks.first().inputs.first()
    return client.post(
        url(
            "trial_value",
            competition,
            task_pk=task.pk,
            patrol_pk=patrol.pk,
            definition_pk=definition.pk,
        ),
        {"value": value},
    )


def test_new_test_patrols_are_numbered_and_named(kisa_a):
    series = kisa_a.series.first()
    with translation.override("fi"):
        first = trials.add_patrol(series)
        second = trials.add_patrol(series)
    assert (first.number, first.name) == (1, "Vartio 1")
    assert (second.number, second.name) == (2, "Vartio 2")


def test_add_rename_delete(client, user, kisa_a):
    series = kisa_a.series.first()
    client.force_login(user)
    client.post(url("trial_add", kisa_a, series_pk=series.pk))
    patrol = series.trial_patrols.get()
    response = client.post(url("trial_rename", kisa_a, patrol_pk=patrol.pk), {"name": "Yliaika"})
    assert "Yliaika" in response.content.decode()
    patrol.refresh_from_db()
    assert patrol.name == "Yliaika"
    client.post(url("trial_rename", kisa_a, patrol_pk=patrol.pk), {"name": "  "})
    patrol.refresh_from_db()
    assert patrol.name  # an empty name falls back to the default
    client.post(url("trial_delete", kisa_a, patrol_pk=patrol.pk))
    assert not series.trial_patrols.exists()


def test_points_are_calculated_among_test_patrols(client, user, kisa_a, median_task):
    series = median_task.series
    client.force_login(user)
    fast = trials.add_patrol(series, "Nopea")
    slow = trials.add_patrol(series, "Hidas")
    save(client, kisa_a, median_task, fast, "0:10:00")
    response = save(client, kisa_a, median_task, slow, "0:20:00")
    content = response.content.decode()
    # Both rows' points are updated: each depends on the other's time.
    assert f'id="trial-points-{fast.pk}"' in content
    assert f'id="trial-points-{slow.pk}"' in content
    cells = trials.calculate(series)
    assert cells[(fast.pk, median_task.pk)] > cells[(slow.pk, median_task.pk)]
    assert TrialValue.objects.get(patrol=slow).value == "1200"


def test_invalid_value_is_not_saved(client, user, kisa_a, median_task):
    patrol = trials.add_patrol(median_task.series)
    client.force_login(user)
    response = save(client, kisa_a, median_task, patrol, "kymmenen")
    assert "cell-invalid" in response.content.decode()
    assert not TrialValue.objects.exists()
    save(client, kisa_a, median_task, patrol, "0:10:00")
    save(client, kisa_a, median_task, patrol, "")
    assert not TrialValue.objects.exists()  # clearing deletes


def test_expected_points_are_checked(client, user, kisa_a, median_task):
    patrol = trials.add_patrol(median_task.series)
    client.force_login(user)
    save(client, kisa_a, median_task, patrol, "0:10:00")
    points = trials.calculate(median_task.series)[(patrol.pk, median_task.pk)]
    target = url("trial_expected", kisa_a, task_pk=median_task.pk, patrol_pk=patrol.pk)
    response = client.post(target, {"expected": str(points).replace(".", ",")})
    assert "badge-ok" in response.content.decode()
    assert Decimal(TrialExpectation.objects.get().points) == points
    response = client.post(target, {"expected": "999"})
    assert "badge-error" in response.content.decode()
    response = client.post(target, {"expected": "abc"})
    assert "cell-invalid" in response.content.decode()
    client.post(target, {"expected": ""})
    assert not TrialExpectation.objects.exists()


def test_matches():
    assert trials.matches("4.5", Decimal("4.5"))
    assert trials.matches("4.50", Decimal("4.5"))
    assert not trials.matches("4", Decimal("4.5"))
    assert trials.matches("S", "S")
    assert not trials.matches("S", Decimal(0))
    assert trials.matches("", Decimal(1)) is None


def test_test_patrols_do_not_touch_real_results(client, user, kisa_a, median_task):
    series = median_task.series
    before = [(r.patrol.id, r.cells) for r in series_results(series).rows]
    version = kisa_a.data_version
    client.force_login(user)
    patrol = trials.add_patrol(series)
    save(client, kisa_a, median_task, patrol, "0:01:00")
    kisa_a.refresh_from_db()
    assert kisa_a.data_version == version
    series.competition = kisa_a
    assert [(r.patrol.id, r.cells) for r in series_results(series).rows] == before


def test_task_editor_shows_test_patrols_and_previews_them(client, user, kisa_a, median_task):
    patrol = trials.add_patrol(median_task.series, "Yliaika")
    client.force_login(user)
    save(client, kisa_a, median_task, patrol, "0:10:00")
    edit = url("task_edit", kisa_a, task_pk=median_task.pk)
    page = client.get(edit)
    assert page.context["trial_grid"][0]["patrol"] == patrol
    assert 'id="trials"' in page.content.decode()
    assert "data-autosave-status" in page.content.decode()
    from competitions.tests.test_tasks import form_data

    data = form_data(page) | {"action": "preview"}
    data["s0-points"] = "50"
    rows = client.post(edit, data).context["previews"][0]["trial_rows"]
    (row,) = rows
    assert row[0].name == "Yliaika"
    assert row[1] != row[2]  # current vs with the edited points


def test_series_test_patrol_page(client, user, kisa_a, median_task):
    patrol = trials.add_patrol(median_task.series)
    TrialExpectation.objects.create(patrol=patrol, task=median_task, points="1")
    client.force_login(user)
    response = client.get(url("series_trials", kisa_a, series_pk=median_task.series_id))
    assert response.status_code == 200
    assert response.context["failed"] == 1  # nothing entered: S, not 1
    assert "data-autosave-status" in response.content.decode()


def test_judges_cannot_use_test_patrols(client, kisa_a, median_task, make_user):
    judge = make_user("judge")
    kisa_a.memberships.create(user=judge, role=Role.JUDGE)
    patrol = trials.add_patrol(median_task.series)
    client.force_login(judge)
    assert (
        client.get(url("series_trials", kisa_a, series_pk=median_task.series_id)).status_code == 403
    )
    assert save(client, kisa_a, median_task, patrol, "1").status_code == 403
    assert client.post(url("trial_delete", kisa_a, patrol_pk=patrol.pk)).status_code == 403
    assert TrialPatrol.objects.filter(pk=patrol.pk).exists()


def test_other_competitions_test_patrol_is_404(client, user, kisa_a, competition, member):
    patrol = trials.add_patrol(kisa_a.series.first())
    client.force_login(user)
    response = client.post(url("trial_rename", competition, patrol_pk=patrol.pk), {"name": "x"})
    assert response.status_code in (403, 404)
    patrol.refresh_from_db()
    assert patrol.name != "x"


def test_unsafe_next_is_ignored(client, user, kisa_a):
    series = kisa_a.series.first()
    client.force_login(user)
    response = client.post(
        url("trial_add", kisa_a, series_pk=series.pk), {"next": "https://evil.example/"}
    )
    assert response.url == url("series_trials", kisa_a, series_pk=series.pk)


def test_calculation_steps_page(client, user, kisa_a, median_task, make_user):
    target = url("task_trace", kisa_a, task_pk=median_task.pk)
    client.force_login(user)
    response = client.get(target)
    assert response.status_code == 200
    first = median_task.series.patrols.first()
    assert response.context["selected"] == f"p-{first.pk}"
    assert response.context["trace"].steps
    patrol = trials.add_patrol(median_task.series, "Yliaika")
    save(client, kisa_a, median_task, patrol, "0:10:00")
    response = client.get(target + f"?patrol=t-{patrol.pk}")
    assert response.context["patrol"].name == "Yliaika"
    assert (
        response.context["trace"].cell
        == trials.calculate(median_task.series)[(patrol.pk, median_task.pk)]
    )
    judge = make_user("judge")
    kisa_a.memberships.create(user=judge, role=Role.JUDGE)
    client.force_login(judge)
    assert client.get(target).status_code == 403
