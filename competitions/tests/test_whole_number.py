"""The whole number input kind (kokonaisluku): only whole numbers are accepted.

Scoring treats it like a number; only result entry is stricter.
"""

import io
from decimal import Decimal

import pytest

from competitions import checkpoints, entry
from competitions import task_editor as te
from competitions.backup import export_xml
from competitions.importer import import_backup
from competitions.models import InputDefinition, InputValue, Patrol, Series, SubTask
from competitions.results import series_results

from .test_entry import post_cell, setup  # noqa: F401 - setup is a fixture
from .test_tasks import create_url, edit_url, form_data
from .test_time_limit import task_data


@pytest.mark.parametrize(
    ("typed", "stored"),
    [
        ("4", "4"),
        ("4,0", "4"),
        (" 12 ", "12"),
        ("-3", "-3"),
        ("1 000", "1000"),
        ("H", "h"),
        ("e", "e"),
        ("kesk", "kesk"),
        ("", None),
    ],
)
def test_whole_numbers_are_accepted(typed, stored):
    assert entry.parse("kokonais", typed) == stored


@pytest.mark.parametrize("typed", ["4,5", "0.1", "-2.5", "abc", "1:30", "nan"])
def test_other_values_are_refused(typed):
    with pytest.raises(entry.InvalidValue):
        entry.parse("kokonais", typed)


def test_whole_number_is_shown_like_a_number():
    assert entry.display("kokonais", "12") == "12"


@pytest.mark.django_db
def test_entry_refuses_a_decimal_in_a_whole_number_input(client, user, setup):  # noqa: F811
    competition, task, patrol, definition = setup
    InputDefinition.objects.filter(pk=definition.pk).update(kind="kokonais")
    client.force_login(user)
    before = InputValue.objects.get(patrol=patrol, definition=definition).value
    response = post_cell(client, competition, task, patrol, definition, "2,5")
    assert 'aria-invalid="true"' in response.content.decode()
    assert InputValue.objects.get(patrol=patrol, definition=definition).value == before
    assert post_cell(client, competition, task, patrol, definition, "3").status_code == 200
    assert InputValue.objects.get(patrol=patrol, definition=definition).value == "3"


@pytest.fixture
def series(competition):
    series = Series.objects.create(competition=competition, name="A")
    for number in (1, 2):
        Patrol.objects.create(series=series, number=number, name=f"V{number}")
    return series


@pytest.mark.django_db
@pytest.mark.parametrize("kind", ["kp", "rp"])
def test_points_and_raw_points_types_keep_a_whole_number_input(client, competition, series, kind):
    client.force_login(competition.created_by)
    data = task_data(kind=kind, points="10", **{"i0-kind": "kokonais"})
    data["s0-best_mode"] = "max"
    response = client.post(create_url(competition, series), data)
    assert response.status_code == 302
    task = series.tasks.get()
    subtask = task.subtasks.get()
    assert [i.kind for i in subtask.inputs.all()] == ["kokonais"]
    # the type stays as chosen (not "template and parameters"), and saving
    # the editor as rendered keeps the whole number input
    assert te.from_subtask(subtask).kind == kind
    page = client.get(edit_url(competition, task))
    again = form_data(page)
    assert again["s0-kind"] == kind and again["s0-i0-kind"] == "kokonais"
    assert client.post(edit_url(competition, task), again).status_code == 302
    assert [i.kind for i in subtask.inputs.all()] == ["kokonais"]


@pytest.mark.django_db
def test_time_types_ignore_a_number_kind(client, competition, series):
    client.force_login(competition.created_by)
    data = task_data(kind="ka", points="10", **{"i0-kind": "kokonais"})
    data["s0-best_mode"] = "min"
    assert client.post(create_url(competition, series), data).status_code == 302
    assert [i.kind for i in series.tasks.get().subtasks.get().inputs.all()] == ["aika"]


@pytest.mark.django_db
def test_whole_number_scores_like_a_number(client, competition, series):
    client.force_login(competition.created_by)
    data = task_data(**{"i0-kind": "kokonais"})
    assert client.post(create_url(competition, series), data).status_code == 302
    task = series.tasks.get()
    task.verified = True
    task.save()
    definition = task.subtasks.get().inputs.get()
    for patrol, typed in zip(series.patrols.order_by("number"), ["7", "3"], strict=True):
        InputValue.objects.create(
            patrol=patrol, definition=definition, value=entry.parse("kokonais", typed)
        )
    cells = {r.patrol.number: r.cells[0] for r in series_results(series).rows}
    assert cells == {1: Decimal("7"), 2: Decimal("3")}


@pytest.mark.django_db
def test_whole_number_can_be_a_count_column():
    stored = te.to_stored(
        te.SubTaskData(
            kind="pk",
            formula="a+b",
            inputs=[
                te.InputData(kind="kokonais", label="Oikein", counted=True),
                te.InputData(kind="piste", label="Väärin", counted=True),
            ],
            expected_count=12,
        )
    )
    assert [(i.kind, i.counted) for i in stored.inputs] == [("kokonais", True), ("piste", True)]


@pytest.mark.django_db
def test_whole_number_survives_a_backup(user, competition, series):
    # a series task and a checkpoint template (stored as JSON in the backup)
    task = series.tasks.create(name="Tieto", formula="ss", verified=True)
    subtask = SubTask.objects.create(task=task, name="a", kind="kp", formula="a")
    definition = InputDefinition.objects.create(subtask=subtask, name="a", kind="kokonais")
    InputValue.objects.create(patrol=series.patrols.first(), definition=definition, value="5")
    checkpoint = checkpoints.create_checkpoint(competition, name="Rasti")
    template_part = SubTask.objects.create(
        task=checkpoint.template, name="a", kind="pk", formula="a", expected_count=10
    )
    template_part.parameters.create(name="vartion_kaava", value="a")
    InputDefinition.objects.create(
        subtask=template_part, name="a", kind="kokonais", label="Oikein", counted=True
    )
    buffer = io.BytesIO()
    export_xml(competition, buffer)
    copy = import_backup(buffer.getvalue(), name="Kopio", slug="kopio", owner=user).competition
    copied = InputDefinition.objects.get(subtask__task__series__competition=copy)
    assert copied.kind == "kokonais"
    assert copied.values.get().value == "5"
    template = copy.checkpoints.get().template
    assert [
        (i.kind, i.counted) for i in InputDefinition.objects.filter(subtask__task=template)
    ] == [("kokonais", True)]
