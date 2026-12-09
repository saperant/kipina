"""The count check of scoring sheets (competitions.count_check): count
columns must add up to the sub-task's expected total; never affects points."""

import io
import re
from decimal import Decimal

import pytest
from django.urls import reverse
from django.utils import translation
from django.utils.translation import ngettext

from competitions import checking, count_check
from competitions.backup import export_xml
from competitions.importer import import_backup
from competitions.models import (
    Checkpoint,
    EntryMode,
    InputDefinition,
    InputValue,
    Patrol,
    Role,
    Series,
    SubTask,
    Task,
)
from competitions.progress import competition_progress
from competitions.results import series_results
from competitions.task_views import copy_task

from .test_double_entry import double, post_cell, text, verified
from .test_tasks import form_data, new_task_data

pytestmark = pytest.mark.django_db


@pytest.fixture
def setup(competition):
    """A sheet of 12 items with columns 0, 0.5 and 1 p; the 0 column is in no formula."""
    series = Series.objects.create(competition=competition, name="Sarja")
    patrols = [Patrol.objects.create(series=series, number=n, name=f"Vartio {n}") for n in (1, 2)]
    task = Task.objects.create(series=series, number=1, name="Ensiapu", formula="ss")
    subtask = SubTask.objects.create(
        task=task, name="a", kind="pk", formula="0.5*b+c", expected_count=12
    )
    inputs = [
        InputDefinition.objects.create(subtask=subtask, name=n, label=label, counted=True)
        for n, label in (("a", "0 p"), ("b", "0,5 p"), ("c", "1 p"))
    ]
    bonus = InputDefinition.objects.create(subtask=subtask, name="d", label="Bonus")
    return {
        "competition": competition,
        "series": series,
        "patrols": patrols,
        "task": task,
        "subtask": subtask,
        "inputs": inputs,
        "bonus": bonus,
    }


def enter(patrol, inputs, values, verification=None):
    for definition, value in zip(inputs, values, strict=True):
        InputValue.objects.update_or_create(
            patrol=patrol,
            definition=definition,
            defaults={"value": value, "verification": verification and value},
        )


def entry_url(setup, mode="value"):
    c, task = setup["competition"], setup["task"]
    url = reverse("competitions:task_entry", kwargs={"slug": c.slug, "task_pk": task.pk})
    return url + ("?mode=verification" if mode == "verification" else "")


def points(setup):
    result = series_results(setup["series"])
    return {row.patrol.number: row.cells[0] for row in result.rows}


# --------------------------------------------------------------------------
# The check


def test_check_of_one_row(setup):
    (rule,) = count_check.rules(setup["task"])
    a, b, c = (d.pk for d in setup["inputs"])
    assert (rule.subtask, rule.expected, rule.inputs) == ("a", 12, [a, b, c])

    def row(**values):
        return count_check.check(rule, lambda pk: values.get({a: "a", b: "b", c: "c"}[pk]))

    assert row(a="2", b="4", c="6") is None  # adds up
    assert row() is None  # not entered yet
    assert row(a="2", b="4") is None  # partly entered
    assert row(a="h", b="4", c="6") is None  # a marker: nothing to check
    mismatch = row(a="1", b="4", c="6")
    assert (mismatch.total, mismatch.whole) == (Decimal(11), True)
    assert "11" in mismatch.text() and "12" in mismatch.text()
    half = row(a="1.5", b="4.5", c="6")  # adds up, but counts are whole numbers
    assert (half.total, half.whole) == (Decimal(12), False)
    assert row(a="2.0", b="4", c="6.00") is None  # compared as decimals


def test_no_check_without_total_or_count_columns(setup):
    subtask = setup["subtask"]
    SubTask.objects.filter(pk=subtask.pk).update(expected_count=None)
    assert count_check.rules(Task.objects.get(pk=setup["task"].pk)) == []
    SubTask.objects.filter(pk=subtask.pk).update(expected_count=12)
    InputDefinition.objects.filter(subtask=subtask).update(counted=False)
    assert count_check.rules(Task.objects.get(pk=setup["task"].pk)) == []


def test_the_unused_zero_column_and_the_check_never_change_points(setup):
    Task.objects.filter(pk=setup["task"].pk).update(verified=True)
    patrol = setup["patrols"][0]
    enter(patrol, setup["inputs"] + [setup["bonus"]], ["2", "4", "6", "1"])
    assert points(setup)[1] == Decimal(8)  # 0.5*4 + 6: neither a nor d is in the formula
    enter(patrol, setup["inputs"][:1], ["5"])  # miscounted: a mismatch
    assert points(setup)[1] == Decimal(8)
    SubTask.objects.filter(pk=setup["subtask"].pk).update(expected_count=None)
    assert points(setup)[1] == Decimal(8)


# --------------------------------------------------------------------------
# Result entry


def test_entry_grid_warns_about_a_row_that_does_not_add_up(client, setup):
    c, (p1, p2) = setup["competition"], setup["patrols"]
    enter(p1, setup["inputs"], ["1", "4", "6"])  # 11
    enter(p2, setup["inputs"], ["2", "4", "6"])  # 12
    client.force_login(c.created_by)
    page = client.get(entry_url(setup))
    rows = {row["patrol"].number: row["counts"] for row in page.context["grid"]}
    expected = text(page, "Counts total %(total)s, expected %(expected)s", total=11, expected=12)
    assert rows == {1: expected, 2: ""}
    html = page.content.decode()
    assert f'id="counts-{p1.pk}" class="counts counts-mismatch"' in html
    assert f'id="counts-{p2.pk}" class="counts"' in html
    assert page.context["count_mismatches"] == 1
    assert "counts-mismatch" not in client.get(entry_url(setup, "verification")).content.decode()


def test_saving_a_cell_updates_the_warning(client, setup):
    c, task, p1 = setup["competition"], setup["task"], setup["patrols"][0]
    a, b, cc = setup["inputs"]
    client.force_login(c.created_by)
    post_cell(client, c, task, p1, a, "1")
    response = post_cell(client, c, task, p1, b, "4")
    assert f'id="counts-{p1.pk}" class="counts" hx-swap-oob="true"' in response.content.decode()
    response = post_cell(client, c, task, p1, cc, "6")  # 11: the row is complete
    html = response.content.decode()
    assert f'id="counts-{p1.pk}" class="counts counts-mismatch" hx-swap-oob="true"' in html
    assert response.context["count_mismatches"] == 1
    html = post_cell(client, c, task, p1, a, "2").content.decode()  # fixed
    assert f'id="counts-{p1.pk}" class="counts" hx-swap-oob="true"' in html
    assert "counts-mismatch" not in html

    # the second entry is checked on its own
    post_cell(client, c, task, p1, a, "2", mode="verification")
    post_cell(client, c, task, p1, b, "4", mode="verification")
    response = post_cell(client, c, task, p1, cc, "6.5", mode="verification")
    assert "counts-mismatch" in response.content.decode()
    whole = text(
        response,
        "Counts must be whole numbers (total %(total)s, expected %(expected)s)",
        total="12,5" if response.headers["Content-Language"] == "fi" else "12.5",
        expected=12,
    )
    assert whole in response.content.decode()


def test_polled_changes_carry_the_warnings(client, setup):
    c, p1 = setup["competition"], setup["patrols"][0]
    enter(p1, setup["inputs"], ["1", "4", "6"])
    client.force_login(c.created_by)
    url = reverse(
        "competitions:entry_changes", kwargs={"slug": c.slug, "task_pk": setup["task"].pk}
    )
    html = client.get(url).content.decode()
    assert f'id="counts-{p1.pk}" class="counts counts-mismatch" hx-swap-oob="true"' in html


def test_dropped_out_patrols_and_tasks_without_a_check_show_nothing(client, setup):
    c, p1 = setup["competition"], setup["patrols"][0]
    enter(p1, setup["inputs"], ["1", "4", "6"])
    Patrol.objects.filter(pk=p1.pk).update(dropped_out_from=1)
    client.force_login(c.created_by)
    assert client.get(entry_url(setup)).context["count_mismatches"] == 0
    SubTask.objects.filter(pk=setup["subtask"].pk).update(expected_count=None)
    page = client.get(entry_url(setup))
    assert not page.context["count_check"] and 'id="counts-' not in page.content.decode()


def test_progress_counts_patrols_whose_counts_do_not_add_up(client, setup):
    c, (p1, p2) = setup["competition"], setup["patrols"]
    enter(p1, setup["inputs"], ["1", "4", "6"])
    enter(p2, setup["inputs"], ["2", "4", "6"])
    InputValue.objects.filter(patrol=p2).update(verification="4")
    InputValue.objects.filter(patrol=p2, definition=setup["inputs"][0]).update(verification="3")
    (progress,) = competition_progress(c)[0].tasks
    assert progress.count_mismatches == 2  # p1 in the first entry, p2 in the second
    client.force_login(c.created_by)
    page = client.get(reverse("competitions:progress", kwargs={"slug": c.slug}))
    with translation.override(page.headers["Content-Language"]):
        message = ngettext(
            "counts don't add up: %(n)s patrol", "counts don't add up: %(n)s patrols", 2
        ) % {"n": 2}
    assert message in page.content.decode()
    assert page.context["series_progress"][0].tasks[0].count_mismatches == 2


def test_double_entry_does_not_check_a_task_whose_counts_do_not_add_up(setup):
    c, (p1, p2) = setup["competition"], setup["patrols"]
    inputs = setup["inputs"] + [setup["bonus"]]
    enter(p1, inputs, ["1", "4", "6", "0"], verification=True)  # agreeing, but 11
    enter(p2, inputs, ["2", "4", "6", "0"], verification=True)
    double(c)
    checking.resync(c)
    assert not verified(setup["task"])
    assert checking.task_counts(setup["task"]).count_mismatches == 1
    enter(p1, inputs[:1], ["2"], verification=True)
    checking.resync(c)
    assert verified(setup["task"])


# --------------------------------------------------------------------------
# The task editor


def counted_task_data(**extra):
    data = new_task_data(
        kind="pk",
        formula="0.5*b+c",
        **{"input_count": "4", "expected_count": "12"},
    )
    data.update(
        {
            "s0-i0-label": "0 p",
            "s0-i0-counted": "on",
            "s0-i1-label": "0,5 p",
            "s0-i1-kind": "piste",
            "s0-i1-counted": "on",
            "s0-i2-label": "1 p",
            "s0-i2-kind": "piste",
            "s0-i2-counted": "on",
            "s0-i3-label": "Bonus",
            "s0-i3-kind": "piste",
        }
    )
    data.update(extra)
    return data


def test_editor_saves_and_shows_the_count_check(client, setup):
    c, series = setup["competition"], setup["series"]
    client.force_login(c.created_by)
    create = reverse("competitions:task_create", kwargs={"slug": c.slug, "series_pk": series.pk})
    response = client.post(create, counted_task_data())
    assert response.status_code == 302, response.context and [
        b["errors"] for b in response.context["blocks"]
    ]
    task = series.tasks.get(name="Uusi tehtava")
    subtask = task.subtasks.get()
    assert subtask.expected_count == 12
    assert [(i.name, i.counted) for i in subtask.inputs.all()] == [
        ("a", True),
        ("b", True),
        ("c", True),
        ("d", False),
    ]

    edit = reverse("competitions:task_edit", kwargs={"slug": c.slug, "task_pk": task.pk})
    page = client.get(edit)
    data = form_data(page)
    assert data["s0-expected_count"] == 12 and data["s0-i0-counted"] == "on"
    assert "s0-i3-counted" not in data
    del data["s0-i1-counted"]
    data["s0-expected_count"] = "10"
    assert client.post(edit, data | {"action": "save"}).status_code == 302
    subtask.refresh_from_db()
    assert subtask.expected_count == 10
    assert [i.counted for i in subtask.inputs.all()] == [True, False, True, False]

    del data["s0-expected_count"]  # no check any more
    assert client.post(edit, data | {"action": "save"}).status_code == 302
    subtask.refresh_from_db()
    assert subtask.expected_count is None

    page = client.get(
        reverse("competitions:series_tasks", kwargs={"slug": c.slug, "series_pk": series.pk})
    )
    assert text(page, "count column") in page.content.decode()


def test_editor_refuses_a_total_without_count_columns_and_counted_times(client, setup):
    c, series = setup["competition"], setup["series"]
    client.force_login(c.created_by)
    create = reverse("competitions:task_create", kwargs={"slug": c.slug, "series_pk": series.pk})
    data = counted_task_data()
    for key in ("s0-i0-counted", "s0-i1-counted", "s0-i2-counted"):
        del data[key]
    response = client.post(create, data)
    assert response.status_code == 200
    assert text(response, "Mark the inputs whose counts add up to the expected total.") in str(
        response.context["blocks"][0]["errors"]
    )

    data = counted_task_data(**{"s0-i1-kind": "aika"})
    response = client.post(create, data)
    assert response.status_code == 200
    assert text(response, "A count column must be a number input.") in str(
        response.context["blocks"][0]["errors"]
    )
    response = client.post(create, counted_task_data(**{"s0-expected_count": "0"}))
    assert response.status_code == 200
    assert not series.tasks.filter(name="Uusi tehtava").exists()


# --------------------------------------------------------------------------
# Copies and backups


def test_task_copy_keeps_the_count_check(setup):
    other = Series.objects.create(competition=setup["competition"], name="Toinen", position=1)
    copy = copy_task(Task.objects.get(pk=setup["task"].pk), other)
    subtask = copy.subtasks.get()
    assert subtask.expected_count == 12
    assert [i.counted for i in subtask.inputs.all()] == [True, True, True, False]


def test_checkpoint_copies_follow_the_template(client, competition):
    owner = competition.memberships.get(role=Role.OWNER).user
    client.force_login(owner)
    series = Series.objects.create(competition=competition, name="A")
    data = counted_task_data() | {"checkpoint_number": "3"}
    del data["number"]
    response = client.post(
        reverse("competitions:checkpoint_create", kwargs={"slug": competition.slug}), data
    )
    assert response.status_code == 302
    checkpoint = Checkpoint.objects.get(competition=competition)
    client.post(
        reverse("competitions:plan", kwargs={"slug": competition.slug}),
        {"series": series.pk, "add": checkpoint.pk},
    )
    subtask = series.tasks.get().subtasks.get()
    assert subtask.expected_count == 12
    assert [i.counted for i in subtask.inputs.all()] == [True, True, True, False]

    # a change on the checkpoint reaches the series
    template = SubTask.objects.get(task=checkpoint.template)
    template.expected_count = 10
    template.save()
    InputDefinition.objects.filter(subtask=template, name="a").update(counted=False)
    from competitions import checkpoints

    checkpoints.sync_all(checkpoint)
    subtask.refresh_from_db()
    assert subtask.expected_count == 10
    assert [i.counted for i in subtask.inputs.all()] == [False, True, True, False]


def exported(competition):
    buffer = io.BytesIO()
    export_xml(competition, buffer)
    return buffer.getvalue()


def count_settings(competition):
    return [
        (st.task.name, st.expected_count, [i.counted for i in st.inputs.all()])
        for st in SubTask.objects.filter(task__series__competition=competition).order_by("pk")
    ]


def test_backup_keeps_the_count_check(setup, user):
    c = setup["competition"]
    enter(setup["patrols"][0], setup["inputs"], ["1", "4", "6"])
    data = exported(c)
    assert b'model="kipina.lukumaarat"' in data
    copy = import_backup(data, name="Copy", slug="copy", owner=user).competition
    assert count_settings(copy) == [("Ensiapu", 12, [True, True, True, False])]

    # old Kipa's (and older Kipinä's) files have none: no check
    old = re.sub(
        rb'\s*<kipina-object model="kipina.lukumaarat".*?</kipina-object>', b"", data, flags=re.S
    )
    assert old != data
    copy = import_backup(old, name="Old", slug="old", owner=user).competition
    copied = count_settings(copy)
    assert copied[0][1] is None and not any(copied[0][2])


def test_backup_keeps_a_checkpoint_templates_count_check(client, competition, user):
    owner = competition.memberships.get(role=Role.OWNER).user
    client.force_login(owner)
    series = Series.objects.create(competition=competition, name="A")
    data = counted_task_data() | {"checkpoint_number": "3"}
    del data["number"]
    client.post(reverse("competitions:checkpoint_create", kwargs={"slug": competition.slug}), data)
    checkpoint = Checkpoint.objects.get(competition=competition)
    client.post(
        reverse("competitions:plan", kwargs={"slug": competition.slug}),
        {"series": series.pk, "add": checkpoint.pk},
    )
    copy = import_backup(exported(competition), name="C", slug="c", owner=user).competition
    template = Checkpoint.objects.get(competition=copy).template.subtasks.get()
    assert template.expected_count == 12
    assert [i.counted for i in template.inputs.all()] == [True, True, True, False]
    assert count_settings(copy) == [("Uusi tehtava", 12, [True, True, True, False])]


def test_competition_in_double_entry_still_works_without_checks(setup):
    """Tasks without a count check keep the plain double-entry rule."""
    c = setup["competition"]
    SubTask.objects.filter(pk=setup["subtask"].pk).update(expected_count=None)
    inputs = setup["inputs"] + [setup["bonus"]]
    for patrol in setup["patrols"]:
        enter(patrol, inputs, ["1", "1", "1", "1"], verification=True)
    c.entry_mode = EntryMode.DOUBLE
    c.save(update_fields=["entry_mode"])
    checking.resync(c)
    assert verified(setup["task"])


def test_editor_moves_an_input_up_without_saving(client, setup):
    """E.g. a 0-point column added last to an existing task, moved first."""
    c, task = setup["competition"], setup["task"]
    client.force_login(c.created_by)
    edit = reverse("competitions:task_edit", kwargs={"slug": c.slug, "task_pk": task.pk})
    data = form_data(client.get(edit))
    bonus = setup["bonus"]
    assert data["s0-i3-id"] == bonus.pk
    page = client.post(edit, data | {"action": "move-input-0-3"})
    assert page.status_code == 200
    moved = form_data(page)
    assert (moved["s0-i2-id"], moved["s0-i2-label"]) == (bonus.pk, "Bonus")
    assert moved["s0-i3-label"] == "1 p" and moved["s0-i3-counted"] == "on"
    assert "s0-i2-counted" not in moved
    assert text(
        page,
        "Input moved. Inputs are named a, b, c… in their order, so check the formulas "
        "that use them before saving.",
    ) in [str(m) for m in page.context["messages"]]
    assert InputDefinition.objects.get(pk=bonus.pk).name == "d"  # nothing saved yet

    moved["s0-formula"] = "0.5*b+d"
    assert client.post(edit, moved | {"action": "save"}).status_code == 302
    names = {i.label: (i.name, i.counted) for i in setup["subtask"].inputs.all()}
    assert names == {
        "0 p": ("a", True),
        "0,5 p": ("b", True),
        "Bonus": ("c", False),
        "1 p": ("d", True),
    }
    # nonsense positions change nothing
    for action in ("move-input-0-0", "move-input-9-1", "move-input-x"):
        assert client.post(edit, moved | {"action": action}).status_code == 200
