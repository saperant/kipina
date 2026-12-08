"""Data entry mode: with double entry a task is checked automatically when
every needed value has two agreeing entries (competitions.checking)."""

import io
import re

import pytest
from django.urls import reverse
from django.utils import translation
from django.utils.translation import gettext

from competitions import checking
from competitions.backup import export_xml
from competitions.importer import import_backup, replace_from_backup
from competitions.models import (
    AuditEntry,
    EntryMode,
    InputDefinition,
    InputValue,
    Membership,
    Patrol,
    Role,
    Series,
    SubTask,
    Task,
)
from competitions.patrol_import import apply_import, plan_import
from competitions.results import series_results

pytestmark = pytest.mark.django_db


@pytest.fixture
def setup(competition):
    """One series, two patrols, a task with two inputs and a second task."""
    series = Series.objects.create(competition=competition, name="Sarja")
    patrols = [Patrol.objects.create(series=series, number=n, name=f"Vartio {n}") for n in (1, 2)]
    task = Task.objects.create(series=series, number=1, name="Ensiapu", formula="ss")
    subtask = SubTask.objects.create(task=task, name="a", formula="a+b")
    inputs = [InputDefinition.objects.create(subtask=subtask, name=n) for n in ("a", "b")]
    other = Task.objects.create(series=series, number=2, name="Suunnistus", formula="ss")
    other_input = InputDefinition.objects.create(
        subtask=SubTask.objects.create(task=other, name="a", formula="a"), name="a"
    )
    return {
        "competition": competition,
        "series": series,
        "patrols": patrols,
        "task": task,
        "inputs": inputs,
        "other": other,
        "other_input": other_input,
    }


def text(response, message, **values):
    """``message`` translated into the response's language."""
    with translation.override(response.headers["Content-Language"]):
        return gettext(message) % values


def set_mode(client, competition, mode):
    return client.post(
        reverse("competitions:settings", kwargs={"slug": competition.slug}),
        {"section": "entry_mode", "mode-entry_mode": mode},
    )


def post_cell(client, competition, task, patrol, definition, value, mode="value"):
    key = f"{patrol.pk}-{definition.pk}"
    row = InputValue.objects.filter(patrol=patrol, definition=definition).first()
    original = (getattr(row, mode) if row else None) or ""
    response = client.post(
        reverse(
            "competitions:save_cell",
            kwargs={
                "slug": competition.slug,
                "task_pk": task.pk,
                "patrol_pk": patrol.pk,
                "definition_pk": definition.pk,
            },
        ),
        {f"c-{key}": value, f"o-{key}": original, "mode": mode},
        headers={"HX-Request": "true"},
    )
    assert response.status_code == 200
    return response


def fill(task, patrols, inputs, value="5", verification="5"):
    for patrol in patrols:
        for definition in inputs:
            InputValue.objects.update_or_create(
                patrol=patrol,
                definition=definition,
                defaults={"value": value, "verification": verification},
            )


def verified(task):
    return Task.all_objects.get(pk=task.pk).verified


def double(competition):
    competition.entry_mode = EntryMode.DOUBLE
    competition.save(update_fields=["entry_mode"])


def test_new_competitions_use_single_entry(competition):
    assert competition.entry_mode == EntryMode.SINGLE


def test_switching_to_double_entry_recomputes_every_task(client, setup):
    c, task, other = setup["competition"], setup["task"], setup["other"]
    fill(task, setup["patrols"], setup["inputs"])  # complete and agreeing
    Task.all_objects.filter(pk=other.pk).update(verified=True)  # no entries at all
    client.force_login(c.created_by)
    set_mode(client, c, EntryMode.DOUBLE)
    c.refresh_from_db()
    assert c.entry_mode == EntryMode.DOUBLE
    assert verified(task) and not verified(other)
    # the switch itself is not recorded task by task
    assert not AuditEntry.objects.filter(kind=AuditEntry.Kind.CHECKED).exists()

    # back to single entry: the flags stay as they are
    set_mode(client, c, EntryMode.SINGLE)
    c.refresh_from_db()
    assert c.entry_mode == EntryMode.SINGLE
    assert verified(task) and not verified(other)


def test_task_becomes_checked_only_when_every_second_entry_agrees(client, setup):
    c, task, patrols, inputs = (setup[k] for k in ("competition", "task", "patrols", "inputs"))
    double(c)
    client.force_login(c.created_by)
    for patrol in patrols:
        for definition in inputs:
            post_cell(client, c, task, patrol, definition, "4,5")
    assert not verified(task)  # no second entries yet
    cells = [(p, d) for p in patrols for d in inputs]
    for patrol, definition in cells[:-1]:
        post_cell(client, c, task, patrol, definition, "4.50", mode="verification")
    assert not verified(task)
    last_patrol, last_input = cells[-1]
    post_cell(client, c, task, last_patrol, last_input, "4", mode="verification")
    assert not verified(task)  # the last entries differ
    response = post_cell(
        client, c, task, last_patrol, last_input, "4,5", mode="verification"
    )  # 4,5 = 4.50 = 4.5 as decimals
    assert verified(task)
    assert 'id="check-status" hx-swap-oob="true"' in response.content.decode()
    # the result is shown now
    c.refresh_from_db()
    setup["series"].competition = c
    row = series_results(setup["series"]).rows[0]
    assert row.cells[0] == 9

    # one audit entry for the automatic change, not one per cell
    auto = AuditEntry.objects.filter(kind=AuditEntry.Kind.CHECKED, task=task)
    assert [(e.old, e.new, e.user_id) for e in auto] == [("False", "True", None)]

    # a changed first entry makes it unchecked again
    post_cell(client, c, task, patrols[0], inputs[0], "6")
    assert not verified(task)
    post_cell(client, c, task, patrols[0], inputs[0], "6", mode="verification")
    assert verified(task)
    # clearing a second entry too
    post_cell(client, c, task, patrols[1], inputs[1], "", mode="verification")
    assert not verified(task)


def test_patrol_changes_and_new_inputs_resync(client, setup):
    c, task, series = setup["competition"], setup["task"], setup["series"]
    fill(task, setup["patrols"], setup["inputs"])
    double(c)
    checking.resync(c)
    assert verified(task)

    late = Patrol.objects.create(series=series, number=3, name="Myöhäinen")
    assert not verified(task)  # its values are missing
    late.dropped_out_from = 1  # dropped out before the task: nothing needed from it
    late.save()
    assert verified(task)
    late.dropped_out_from = None
    late.save()
    assert not verified(task)
    late.delete()
    assert verified(task)

    new_input = InputDefinition.objects.create(subtask=task.subtasks.get(), name="c")
    assert not verified(task)
    new_input.delete()
    assert verified(task)


def test_dropping_out_on_the_definition_page_resyncs(client, setup):
    c, task, series = setup["competition"], setup["task"], setup["series"]
    patrols = setup["patrols"]
    fill(task, patrols[:1], setup["inputs"])  # patrol 2 has nothing
    double(c)
    checking.resync(c)
    assert not verified(task)
    client.force_login(c.created_by)
    prefix = f"p{series.pk}"
    data = {
        "section": "patrols",
        "series": series.pk,
        f"{prefix}-TOTAL_FORMS": 2,
        f"{prefix}-INITIAL_FORMS": 2,
    }
    for i, patrol in enumerate(patrols):
        data[f"{prefix}-{i}-id"] = patrol.pk
        data[f"{prefix}-{i}-outside_from"] = ""
        data[f"{prefix}-{i}-dropped_out_from"] = 1 if patrol == patrols[1] else ""
    client.post(reverse("competitions:settings", kwargs={"slug": c.slug}), data)
    assert verified(task)


def test_a_task_without_needed_values_is_checked(setup):
    c, other = setup["competition"], setup["other"]
    Patrol.objects.filter(series=setup["series"]).update(dropped_out_from=1)
    double(c)
    checking.resync(c)
    assert verified(other)


def test_manual_toggle_is_hidden_and_refused_in_double_entry(client, setup):
    c, task = setup["competition"], setup["task"]
    client.force_login(c.created_by)
    page_url = reverse("competitions:task_entry", kwargs={"slug": c.slug, "task_pk": task.pk})
    toggle = reverse("competitions:toggle_verified", kwargs={"slug": c.slug, "task_pk": task.pk})
    assert toggle in client.get(page_url).content.decode()  # single entry: the button is there

    double(c)
    page = client.get(page_url)
    html = page.content.decode()
    assert toggle not in html
    assert page.context["check"].second_missing == 4
    assert text(page, "second entries missing: %(n)s", n=4) in html
    assert client.post(toggle).status_code == 403
    assert not verified(task)


def test_progress_page_shows_what_is_missing(client, setup):
    c, task = setup["competition"], setup["task"]
    fill(task, setup["patrols"], setup["inputs"], verification=None)
    InputValue.objects.filter(patrol=setup["patrols"][0]).update(verification="7")
    double(c)
    checking.resync(c)
    client.force_login(c.created_by)
    page = client.get(reverse("competitions:progress", kwargs={"slug": c.slug}))
    html = page.content.decode()
    assert text(page, "second entries missing: %(n)s", n=2) in html
    assert text(page, "entries differ: %(n)s", n=2) in html
    assert page.context["series_progress"][0].tasks[0].check.second_missing == 2


def test_only_owners_change_the_entry_mode(client, setup, make_user):
    c = setup["competition"]
    organiser = make_user("org")
    Membership.objects.create(competition=c, user=organiser, role=Role.ORGANISER)
    client.force_login(organiser)
    page = client.get(reverse("competitions:settings", kwargs={"slug": c.slug}))
    assert page.context["mode_form"] is None
    assert 'value="entry_mode"' not in page.content.decode()
    assert set_mode(client, c, EntryMode.DOUBLE).status_code == 403
    c.refresh_from_db()
    assert c.entry_mode == EntryMode.SINGLE

    client.force_login(c.created_by)
    page = client.get(reverse("competitions:settings", kwargs={"slug": c.slug}))
    assert 'value="entry_mode"' in page.content.decode()
    assert set_mode(client, c, "nonsense").status_code == 200
    c.refresh_from_db()
    assert c.entry_mode == EntryMode.SINGLE


def exported(competition):
    buffer = io.BytesIO()
    export_xml(competition, buffer)
    return buffer.getvalue()


def without_mode(data):
    """A backup with Kipinä's settings but no data entry mode (an older Kipinä)."""
    old = re.sub(rb'<field name="syottotapa"[^>]*>[^<]*</field>', b"", data)
    assert old != data and b'model="kipina.asetukset"' in old
    return old


def test_backup_keeps_the_entry_mode(setup, user):
    c, task = setup["competition"], setup["task"]
    fill(task, setup["patrols"], setup["inputs"])
    double(c)
    checking.resync(c)
    data = exported(c)
    assert b'model="kipina.asetukset"' in data and b'name="syottotapa"' in data
    copy = import_backup(data, name="Copy", slug="copy", owner=user).competition
    assert copy.entry_mode == EntryMode.DOUBLE
    assert Task.objects.get(series__competition=copy, name="Ensiapu").verified
    assert not Task.objects.get(series__competition=copy, name="Suunnistus").verified

    # a backup without the setting gives single entry
    old_kipa = data.replace(b'model="kipina.asetukset"', b'model="kipina.unknown"')
    assert import_backup(old_kipa, name="K", slug="k", owner=user).competition.entry_mode == (
        EntryMode.SINGLE
    )
    old = without_mode(data)
    assert import_backup(old, name="Old", slug="old", owner=user).competition.entry_mode == (
        EntryMode.SINGLE
    )


def test_replace_recomputes_double_entry_tasks(setup, user):
    c, task = setup["competition"], setup["task"]
    fill(task, setup["patrols"], setup["inputs"])
    single = exported(c)  # single entry, Ensiapu not checked in the file
    assert not verified(task)
    double(c)
    # no mode in the file: the competition keeps its own
    replace_from_backup(c, without_mode(single))
    c.refresh_from_db()
    assert c.entry_mode == EntryMode.DOUBLE
    assert Task.objects.get(series__competition=c, name="Ensiapu").verified

    replace_from_backup(c, single)  # the file's mode wins when it has one
    c.refresh_from_db()
    assert c.entry_mode == EntryMode.SINGLE
    assert not Task.objects.get(series__competition=c, name="Ensiapu").verified


def test_imported_patrols_uncheck_the_task(setup):
    c, task = setup["competition"], setup["task"]
    fill(task, setup["patrols"], setup["inputs"])
    double(c)
    checking.resync(c)
    assert verified(task)
    plan = plan_import(c, [["7", "Uudet"]], {"number": 0, "name": 1}, series=setup["series"])
    apply_import(c, plan)
    assert setup["series"].patrols.filter(number=7).exists()
    assert not verified(task)
