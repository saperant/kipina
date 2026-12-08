"""Task names with ä, ö and å (old Kipa refused them; Kipinä must not).

A task's name is also its key in formulas (``...öljyntorjunta.a.a``), so
the formula language has to take any letter, not only ASCII."""

from decimal import Decimal

import pytest
from django.urls import reverse
from django.utils import translation

from competitions.importer import import_backup
from competitions.models import InputValue, Task
from competitions.results import series_results
from competitions.tests.test_backup import exported
from competitions.tests.test_tasks import DATA, create_url, new_task_data, without_checkpoints

pytestmark = pytest.mark.django_db

NAMES = ["Ensiapu ja ärsykkeet", "Öljyntorjunta", "Åland"]


@pytest.fixture
def setup(client, user):
    competition = without_checkpoints(
        import_backup(DATA / "kisa_a.xml.gz", name="Kisa", slug="kisa", owner=user).competition
    )
    series = competition.series.first()
    client.force_login(user)
    for i, name in enumerate(NAMES):
        short = "Ä-ty" if i == 0 else ""
        data = new_task_data() | {"name": name, "short_name": short, "number": str(30 + i)}
        assert client.post(create_url(competition, series), data).status_code == 302
    # A task whose formula uses another task's result by name.
    data = new_task_data(kind="pk", formula="a+...öljyntorjunta.a.a.vartio*10") | {
        "name": "Viittaus",
        "number": "40",
    }
    response = client.post(create_url(competition, series), data)
    assert response.status_code == 302, response.context["form"].errors
    patrol = series.patrols.first()
    for value, name in zip(["1", "2", "3", "4"], [*NAMES, "Viittaus"], strict=True):
        task = series.tasks.get(name=name)
        InputValue.objects.create(
            patrol=patrol, definition=task.subtasks.get().inputs.get(), value=value
        )
    series.tasks.filter(name__in=[*NAMES, "Viittaus"]).update(verified=True)
    return competition, series, patrol


def points(series, patrol):
    series.competition.refresh_from_db()
    result = series_results(series)
    row = next(r for r in result.rows if r.patrol.id == patrol.pk)
    tasks = list(series.tasks.all())
    return {t.name: row.cells[i] for i, t in enumerate(tasks)}


def test_form_accepts_nordic_letters_and_results_are_calculated(setup):
    competition, series, patrol = setup
    assert series.tasks.get(name="Ensiapu ja ärsykkeet").label == "Ä-ty"
    cells = points(series, patrol)
    assert cells["Ensiapu ja ärsykkeet"] == Decimal("1.0")
    assert cells["Öljyntorjunta"] == Decimal("2.0")
    assert cells["Åland"] == Decimal("3.0")
    assert cells["Viittaus"] == Decimal("24.0")  # 4 + 2 * 10


def test_results_page_shows_them(setup, client):
    competition, series, _patrol = setup
    response = client.get(
        reverse(
            "competitions:series_results",
            kwargs={"slug": competition.slug, "series_pk": series.pk},
        )
    )
    assert response.status_code == 200
    content = response.content.decode()
    assert "Ä-ty" in content
    assert "Öljyntorjunta" in content
    assert "Åland" in content


def test_backup_round_trip_keeps_them(setup, user):
    competition, series, patrol = setup
    copy = import_backup(exported(competition), name="Kopio", slug="kopio", owner=user).competition
    copied = copy.series.get(name=series.name)
    names = set(Task.all_objects.filter(series=copied).values_list("name", flat=True))
    assert set(NAMES) <= names
    assert copied.tasks.get(name="Ensiapu ja ärsykkeet").short_name == "Ä-ty"
    copied_patrol = copied.patrols.get(number=patrol.number)
    assert points(copied, copied_patrol) == points(series, patrol)


def test_parameter_names_may_have_nordic_letters(client, setup):
    competition, series, _patrol = setup
    data = new_task_data(kind="custom", formula="a*kerroin_ä", parameters="kerroin_ä = 3") | {
        "name": "Kerroin",
        "number": "41",
    }
    assert client.post(create_url(competition, series), data).status_code == 302
    subtask = series.tasks.get(name="Kerroin").subtasks.get()
    assert [(p.name, p.value) for p in subtask.parameters.all()] == [("kerroin_ä", "3")]


def test_a_bad_parameter_name_gets_a_finnish_error(client, setup):
    competition, series, _patrol = setup
    data = new_task_data(kind="custom", formula="a*x", parameters="2x = 3") | {"name": "Kerroin"}
    with translation.override("fi"):
        response = client.post(create_url(competition, series), data)
    assert response.status_code == 200
    assert "Parametrit, rivi 1: kirjoita nimi = arvo." in response.content.decode()
    assert not series.tasks.filter(name="Kerroin").exists()
