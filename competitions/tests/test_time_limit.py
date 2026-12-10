"""The time limit (aikaraja) of a sub-task, the target time type and mm:ss inputs.

Jäpi's examples: a building task (points, 60 min, 15 min overtime → 0), a
rogaining (collected points interpolated, then the time limit) and a target
time (full points up to 4:25, 15 min overtime → 0).
"""

from decimal import Decimal

import pytest
from django.urls import reverse

from competitions import entry
from competitions import task_editor as te
from competitions.models import InputValue, Patrol, Series
from competitions.results import series_results

from .test_tasks import create_url, edit_url, form_data

pytestmark = pytest.mark.django_db


@pytest.fixture
def series(competition):
    series = Series.objects.create(competition=competition, name="A")
    for number in (1, 2, 3, 4):
        Patrol.objects.create(series=series, number=number, name=f"V{number}")
    return series


def task_data(**subtask):
    data = {
        "name": "Rakennus",
        "short_name": "",
        "max_points": "",
        "formula": "ss",
        "subtask_count": "1",
        "s0-input_count": "2",
        "s0-kind": "kp",
        "s0-best_mode": "max",
        "s0-zero_mode": "median",
        "s0-zero_factor": "0.5",
        "s0-i0-label": "Pisteet",
        "s0-i0-kind": "piste",
        "s0-i1-label": "",
        "s0-i1-kind": "piste",
        "action": "save",
    }
    data.update({f"s0-{k}": v for k, v in subtask.items()})
    return data


def create(client, competition, series, **subtask):
    client.force_login(competition.created_by)
    response = client.post(create_url(competition, series), task_data(**subtask))
    assert response.status_code == 302, response.context and [
        b["errors"] for b in response.context["blocks"]
    ]
    task = series.tasks.get()
    task.verified = True
    task.save()
    return task


def enter(task, values):
    """values: {patrol number: [value per input, as typed]}"""
    inputs = list(task.subtasks.get().inputs.all())
    for number, typed in values.items():
        patrol = task.series.patrols.get(number=number)
        for definition, text in zip(inputs, typed, strict=False):
            InputValue.objects.create(
                patrol=patrol, definition=definition, value=entry.parse(definition.kind, text)
            )


def points(series):
    return {r.patrol.number: r.cells[0] for r in series_results(series).rows}


def test_building_task_overtime_entered_as_mm_ss(client, competition, series):
    task = create(
        client,
        competition,
        series,
        time_limit="on",
        time_mode="overtime",
        zero_overtime="15:00",
    )
    subtask = task.subtasks.get()
    assert [(i.name, i.kind, i.label) for i in subtask.inputs.all()] == [
        ("a", "piste", "Pisteet"),
        ("b", "mmss", "Ylitysaika"),
    ]
    enter(task, {1: ["10", "0:00"], 2: ["10", "7:30"], 3: ["10", "7:20"], 4: ["10", "20:00"]})
    assert points(series) == {
        1: Decimal("10.0"),
        2: Decimal("5.0"),
        3: Decimal("5.1"),  # 10 × (900 − 440) / 900 = 5.11
        4: Decimal("0.0"),
    }


def test_rogaining_interpolates_collected_points_then_the_time_limit(client, competition, series):
    task = create(
        client,
        competition,
        series,
        kind="rp",
        points="78",
        best_mode="max",
        zero_mode="median",
        zero_factor="0.5",
        time_limit="on",
        time_mode="start_end",
        allowed_time="1:00:00",
        zero_overtime="15:00",
    )
    kinds = [i.kind for i in task.subtasks.get().inputs.all()]
    assert kinds == ["piste", "aika", "aika"]
    enter(
        task,
        {
            1: ["78", "10:00:00", "11:00:00"],  # best, in time: 78
            2: ["78", "10:00:00", "11:07:30"],  # best, 7.5 min over: half
            3: ["40", "10:00:00", "10:50:00"],
            4: ["20", "10:00:00", "10:55:00"],
        },
    )
    result = points(series)
    assert result[1] == Decimal("78.0")
    assert result[2] == Decimal("39.0")
    # median 59, zero point 29.5: 40 → 78 × (40 − 29.5) / (78 − 29.5) = 16.9
    assert result[3] == Decimal("16.9")
    assert result[4] == Decimal("0.0")


def test_target_time(client, competition, series):
    task = create(
        client,
        competition,
        series,
        kind="ta",
        points="20",
        time_mode="duration",
        allowed_time="4:25:00",
        zero_overtime="15:00",
        **{"t0-label": "Suoritusaika"},
    )
    subtask = task.subtasks.get()
    assert subtask.kind == "ka"
    assert [(i.kind, i.label) for i in subtask.inputs.all()] == [("aika", "Suoritusaika")]
    enter(task, {1: ["4:00:00"], 2: ["4:25:00"], 3: ["4:32:30"], 4: ["4:45:00"]})
    assert points(series) == {
        1: Decimal("20.0"),
        2: Decimal("20.0"),
        3: Decimal("10.0"),
        4: Decimal("0.0"),
    }


def test_exact_halves_in_both_rule_profiles(client, competition, series):
    """Multiplying before dividing: 1 point × 225/900 = 0.25 → 0.3 also in legacy."""
    competition.scoring_rules = "legacy"
    competition.save()
    task = create(
        client, competition, series, time_limit="on", time_mode="overtime", zero_overtime="15:00"
    )
    enter(task, {1: ["1", "11:15"]})
    assert points(series)[1] == Decimal("0.3")


def test_missing_time_shows_s(client, competition, series):
    task = create(
        client, competition, series, time_limit="on", time_mode="overtime", zero_overtime="15"
    )
    enter(task, {1: ["10"]})
    assert points(series)[1] == "S"


@pytest.mark.parametrize(
    "subtask",
    [
        {"time_limit": "on", "time_mode": "overtime", "zero_overtime": "15:00"},
        {
            "kind": "rp",
            "points": "50",
            "time_limit": "on",
            "time_mode": "start_end",
            "allowed_time": "1:00:00",
            "zero_overtime": "15:00",
        },
        {
            "kind": "pk",
            "formula": "a*2",
            "time_limit": "on",
            "time_mode": "duration",
            "allowed_time": "0:45:00",
            "zero_overtime": "10:00",
        },
        {"kind": "ta", "points": "20", "allowed_time": "4:25:00", "zero_overtime": "15:00"},
    ],
)
def test_editor_reads_back_what_it_stored(client, competition, series, subtask):
    task = create(client, competition, series, **subtask)
    data = te.from_subtask(task.subtasks.get())
    assert data.kind == subtask.get("kind", "kp")
    assert data.time_limit
    assert data.time_mode == subtask.get("time_mode", "duration")
    # Saving the page unchanged stores the same.
    before = [(p.name, p.value) for p in task.subtasks.get().parameters.all()]
    page = client.get(edit_url(competition, task))
    response = client.post(edit_url(competition, task), form_data(page) | {"action": "save"})
    assert response.status_code == 302
    subtask_row = task.subtasks.get()
    assert [(p.name, p.value) for p in subtask_row.parameters.all()] == before


def test_turning_the_time_limit_off_removes_its_input_and_parameters(client, competition, series):
    task = create(
        client, competition, series, time_limit="on", time_mode="overtime", zero_overtime="15:00"
    )
    page = client.get(edit_url(competition, task))
    data = form_data(page) | {"action": "save"}
    data.pop("s0-time_limit")
    response = client.post(edit_url(competition, task), data)
    assert response.status_code == 302
    subtask = task.subtasks.get()
    assert (subtask.formula, list(subtask.parameters.all())) == ("a", [])
    assert [i.kind for i in subtask.inputs.all()] == ["piste"]


def test_time_limit_needs_its_times(client, competition, series):
    client.force_login(competition.created_by)
    response = client.post(
        create_url(competition, series),
        task_data(time_limit="on", time_mode="duration", zero_overtime="15:00"),
    )
    assert response.status_code == 200
    assert response.context["blocks"][0]["errors"]
    response = client.post(
        create_url(competition, series),
        task_data(time_limit="on", time_mode="overtime", zero_overtime="0:00"),
    )
    assert response.status_code == 200


def test_editor_page_shows_the_time_limit(client, competition, series):
    task = create(
        client, competition, series, time_limit="on", time_mode="overtime", zero_overtime="15:00"
    )
    html = client.get(edit_url(competition, task)).content.decode()
    assert 'name="s0-zero_overtime"' in html and 'value="15:00"' in html
    assert 'name="s0-t0-label"' in html


def test_entry_grid_takes_mm_ss(client, competition, series):
    task = create(
        client, competition, series, time_limit="on", time_mode="overtime", zero_overtime="15:00"
    )
    url = reverse("competitions:task_entry", kwargs={"slug": competition.slug, "task_pk": task.pk})
    assert "mm:ss" in client.get(url).content.decode()


def test_if_formula_works_like_case(client, competition, series):
    """The built-in help's example of conditions in a points formula."""
    task = create(
        client,
        competition,
        series,
        kind="pk",
        formula="if(a<=3600, 10, if(a<=4500, 5, 0))",
        **{"i0-kind": "aika", "i0-label": "Aika"},
    )
    enter(task, {1: ["0:50:00"], 2: ["1:00:00"], 3: ["1:10:00"], 4: ["2:00:00"]})
    assert points(series) == {
        1: Decimal("10.0"),
        2: Decimal("10.0"),
        3: Decimal("5.0"),
        4: Decimal("0.0"),
    }


@pytest.mark.parametrize(
    ("typed", "stored"),
    [("7:20", "440"), ("7", "420"), ("15:00", "900"), ("1:07:20", "4040"), ("h", "h")],
)
def test_short_time_parsing(typed, stored):
    assert entry.parse("mmss", typed) == stored


def test_short_time_display_and_errors():
    assert entry.display("mmss", "440") == "7:20"
    assert entry.display("mmss", "4040") == "67:20"
    for typed in ("7:60", "7,5", "abc"):
        with pytest.raises(entry.InvalidValue):
            entry.parse("mmss", typed)


def test_time_limit_survives_a_backup(client, competition, series, user):
    import io

    from competitions.backup import export_xml
    from competitions.importer import import_backup
    from competitions.models import InputDefinition

    task = create(
        client, competition, series, time_limit="on", time_mode="overtime", zero_overtime="15:00"
    )
    enter(task, {1: ["10", "7:30"]})
    buffer = io.BytesIO()
    export_xml(competition, buffer)
    copy = import_backup(buffer.getvalue(), name="Kopio", slug="kopio", owner=user).competition
    kinds = set(
        InputDefinition.objects.filter(subtask__task__series__competition=copy).values_list(
            "kind", flat=True
        )
    )
    assert "mmss" in kinds
    copied = copy.series.get()
    assert points(copied)[1] == Decimal("5.0")
