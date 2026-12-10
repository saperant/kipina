"""Checkpoints (rastit), the route planner and hidden tasks."""

from pathlib import Path

import pytest
from django.urls import reverse

from competitions import checkpoints
from competitions.importer import import_backup
from competitions.models import (
    Checkpoint,
    InputDefinition,
    InputValue,
    Patrol,
    Role,
    Series,
    Task,
)
from competitions.results import series_results

from .test_tasks import FIXTURES as IMPORTABLE
from .test_tasks import all_results, form_data, new_task_data, without_checkpoints

pytestmark = pytest.mark.django_db

DATA = Path(__file__).resolve().parents[2] / "scoring" / "tests" / "data" / "fixtures"


def url(name, competition, **kwargs):
    return reverse(f"competitions:{name}", kwargs={"slug": competition.slug, **kwargs})


def checkpoint_data(name="Ensiapu", number="5", **subtask):
    data = new_task_data(**subtask) | {"name": name, "checkpoint_number": number}
    del data["number"]
    return data


@pytest.fixture
def setup(competition, client):
    """Two series with patrols, a checkpoint in both, an owner logged in."""
    owner = competition.memberships.get(role=Role.OWNER).user
    client.force_login(owner)
    a = Series.objects.create(competition=competition, name="A", position=0)
    b = Series.objects.create(competition=competition, name="B", position=1)
    for series in (a, b):
        for n in (1, 2):
            Patrol.objects.create(series=series, number=n, name=f"{series.name}{n}")
    response = client.post(url("checkpoint_create", competition), checkpoint_data())
    assert response.status_code == 302, response.context and response.context["form"].errors
    checkpoint = Checkpoint.objects.get(competition=competition)
    for series in (a, b):
        client.post(url("plan", competition), {"series": series.pk, "add": checkpoint.pk})
    return competition, checkpoint, a, b


def add_task(series, name, number):
    """A plain series task with one input."""
    task = Task.objects.create(series=series, name=name, number=number)
    subtask = task.subtasks.create(name="a", kind="kp", formula="a")
    subtask.inputs.create(name="a", kind="piste", label="Pisteet")
    return task


def enter(task, patrol, value):
    definition = InputDefinition.objects.get(subtask__task=task)
    return InputValue.objects.create(patrol=patrol, definition=definition, value=value)


# --------------------------------------------------------------------------
# Checkpoints and their linked tasks


def test_checkpoint_template_is_not_a_series_task(setup):
    competition, checkpoint, a, b = setup
    template = checkpoint.template
    assert template.series is None and template.name == "Ensiapu"
    assert checkpoint.number == 5
    assert template not in Task.objects.all()  # not in results, entry, jump…
    assert Task.objects.filter(checkpoint=checkpoint).count() == 2


def test_adding_to_series_copies_the_definition(setup):
    competition, checkpoint, a, b = setup
    task = a.tasks.get()
    assert (task.name, task.number, task.checkpoint, task.own_scoring) == (
        "Ensiapu",
        1,
        checkpoint,
        False,
    )
    template_input = InputDefinition.objects.get(subtask__task=checkpoint.template)
    linked_input = InputDefinition.objects.get(subtask__task=task)
    assert linked_input.source == template_input
    assert (linked_input.label, linked_input.kind) == ("Pisteet", "piste")
    assert linked_input.subtask.source == template_input.subtask


def test_editing_the_checkpoint_updates_every_series_and_keeps_values(setup, client):
    competition, checkpoint, a, b = setup
    task_a = a.tasks.get()
    value = enter(task_a, a.patrols.first(), "7")
    edit = url("checkpoint_edit", competition, checkpoint_pk=checkpoint.pk)
    data = form_data(client.get(edit))
    data |= {"short_name": "EA", "max_points": "10", "s0-i0-label": "Pisteet (0-10)"}
    data |= {"s0-i1-label": "Bonus", "s0-kind": "pk", "s0-formula": "a+b", "action": "save"}
    response = client.post(edit, data)
    assert response.status_code == 302, response.context["form"].errors
    for series in (a, b):
        task = series.tasks.get()
        assert (task.short_name, task.max_points) == ("EA", "10")
        subtask = task.subtasks.get()
        assert subtask.kind == "pk"
        assert [(i.name, i.label) for i in subtask.inputs.all()] == [
            ("a", "Pisteet (0-10)"),
            ("b", "Bonus"),
        ]
    value.refresh_from_db()  # the same input row: the value stays
    assert value.definition.label == "Pisteet (0-10)"
    assert series_results(a).rows[0].cells[0] is not None


def test_removing_a_checkpoint_input_with_values_needs_confirmation(setup, client):
    competition, checkpoint, a, b = setup
    edit = url("checkpoint_edit", competition, checkpoint_pk=checkpoint.pk)
    data = form_data(client.get(edit))
    data |= {"s0-kind": "pk", "s0-formula": "a+b", "s0-i1-label": "Bonus", "action": "save"}
    client.post(edit, data)
    task_b = b.tasks.get()
    bonus = InputDefinition.objects.get(subtask__task=task_b, name="b")
    InputValue.objects.create(patrol=b.patrols.first(), definition=bonus, value="2")
    data = form_data(client.get(edit)) | {"s0-formula": "a", "s0-i1-label": "", "action": "save"}
    response = client.post(edit, data)
    assert response.status_code == 200
    assert response.context["lost"] == 1
    assert InputValue.objects.filter(definition=bonus).exists()
    response = client.post(edit, data | {"confirm_delete": "1"})
    assert response.status_code == 302
    assert not InputDefinition.objects.filter(pk=bonus.pk).exists()


def test_checkpoint_preview_shows_each_series(setup, client):
    competition, checkpoint, a, b = setup
    enter(a.tasks.get(), a.patrols.first(), "4")
    edit = url("checkpoint_edit", competition, checkpoint_pk=checkpoint.pk)
    data = form_data(client.get(edit)) | {"action": "preview"}
    previews = client.post(edit, data).context["previews"]
    assert [p["series"] for p in previews] == [a, b]
    assert previews[0]["rows"][0][2] == 4


def test_checkpoint_number_is_optional_and_can_be_shared(setup, client):
    """The number is the place (rasti); several task templates can share it."""
    competition, checkpoint, a, b = setup
    response = client.post(url("checkpoint_create", competition), checkpoint_data("Kartta", ""))
    assert response.status_code == 302
    kartta = Checkpoint.objects.get(tasks__name="Kartta", tasks__series=None)
    assert kartta.number is None
    response = client.post(url("checkpoint_create", competition), checkpoint_data("Solmut", "5"))
    assert response.status_code == 302
    assert competition.checkpoints.filter(number=5).count() == 2
    # numbered ones first, then those without a number
    assert list(competition.checkpoints.all())[-1] == kartta
    page = client.get(url("checkpoint_list", competition)).content.decode()
    assert 'title="Rasti">5<' in page


def test_competition_without_checkpoint_numbers_never_says_rasti(setup, client):
    """Task templates are not places: without numbers, building pages don't say rasti."""
    competition, checkpoint, a, b = setup
    competition.checkpoints.update(number=None)
    task = a.tasks.get()
    pages = [
        url("checkpoint_list", competition),
        url("plan", competition),
        url("checkpoint_edit", competition, checkpoint_pk=checkpoint.pk),
        url("checkpoint_create", competition),
        url("series_tasks", competition, series_pk=a.pk),
        url("task_edit", competition, task_pk=task.pk),
    ]
    for page in pages:
        text = client.get(page).content.decode().lower()
        # the task template form's optional field is the only place
        field_help = (
            "vapaaehtoinen: sen rastin numero, jolla tehtävä tehdään, suunnittelua ja "
            "rastipapereita varten. samalla rastilla voi olla useita tehtäviä."
        )
        text = text.replace(">rasti</label>", "").replace(field_help, "")
        assert "rasti" not in text, page


def test_checkpoint_name_must_be_unique_and_free_in_its_series(setup, client):
    competition, checkpoint, a, b = setup
    add_task(a, "Kartta", 2)
    response = client.post(url("checkpoint_create", competition), checkpoint_data("Ensi apu", 6))
    assert "name" in response.context["form"].errors  # same key as Ensiapu
    edit = url("checkpoint_edit", competition, checkpoint_pk=checkpoint.pk)
    data = form_data(client.get(edit)) | {"name": "Kartta", "action": "save"}
    assert "name" in client.post(edit, data).context["form"].errors


def test_linked_task_is_edited_on_the_checkpoint(setup, client):
    competition, checkpoint, a, b = setup
    task = a.tasks.get()
    response = client.get(url("task_edit", competition, task_pk=task.pk))
    assert response.templates[0].name == "competitions/task_linked.html"
    assert url("checkpoint_edit", competition, checkpoint_pk=checkpoint.pk) in (
        response.content.decode()
    )


def test_own_scoring_for_one_series(setup, client):
    competition, checkpoint, a, b = setup
    task_b = b.tasks.get()
    client.post(url("task_scoring", competition, task_pk=task_b.pk), {"own": "1"})
    task_b.refresh_from_db()
    assert task_b.own_scoring
    # the series' own editor: scoring is editable, the name comes from the checkpoint
    edit_b = url("task_edit", competition, task_pk=task_b.pk)
    page = client.get(edit_b)
    assert page.context["form"].fields["name"].disabled
    data = form_data(page) | {"formula": "a*2", "name": "Muu", "action": "save"}
    assert client.post(edit_b, data).status_code == 302
    task_b.refresh_from_db()
    assert (task_b.formula, task_b.name) == ("a*2", "Ensiapu")
    # checkpoint changes: B keeps its scoring but follows the name
    edit = url("checkpoint_edit", competition, checkpoint_pk=checkpoint.pk)
    data = form_data(client.get(edit)) | {"name": "Ensiapu2", "formula": "a+1", "action": "save"}
    assert client.post(edit, data).status_code == 302
    task_b.refresh_from_db()
    assert (task_b.formula, task_b.name) == ("a*2", "Ensiapu2")
    assert a.tasks.get().formula == "a+1"
    # back to the checkpoint's scoring
    client.post(url("task_scoring", competition, task_pk=task_b.pk), {"own": "0"})
    task_b.refresh_from_db()
    assert (task_b.own_scoring, task_b.formula) == (False, "a+1")


def test_going_back_to_checkpoint_scoring_confirms_lost_values(setup, client):
    competition, checkpoint, a, b = setup
    task_b = b.tasks.get()
    client.post(url("task_scoring", competition, task_pk=task_b.pk), {"own": "1"})
    edit_b = url("task_edit", competition, task_pk=task_b.pk)
    data = form_data(client.get(edit_b))
    data |= {"s0-kind": "pk", "s0-formula": "a+b", "s0-i1-label": "Oma", "action": "save"}
    assert client.post(edit_b, data).status_code == 302
    own_input = InputDefinition.objects.get(subtask__task=task_b, name="b")
    InputValue.objects.create(patrol=b.patrols.first(), definition=own_input, value="1")
    scoring = url("task_scoring", competition, task_pk=task_b.pk)
    response = client.post(scoring, {"own": "0"})
    assert response.status_code == 200  # asks first
    task_b.refresh_from_db()
    assert task_b.own_scoring
    client.post(scoring, {"own": "0", "confirm_delete": "1"})
    task_b.refresh_from_db()
    assert not task_b.own_scoring
    assert not InputDefinition.objects.filter(pk=own_input.pk).exists()


def test_copying_a_checkpoint_task_keeps_the_link(setup, client, competition):
    competition, checkpoint, a, b = setup
    c = Series.objects.create(competition=competition, name="C", position=2)
    task = a.tasks.get()
    client.post(url("task_copy", competition, series_pk=c.pk), {"tasks": [task.pk]})
    copy = c.tasks.get()
    assert copy.checkpoint == checkpoint
    assert InputDefinition.objects.get(subtask__task=copy).source.subtask.task == (
        checkpoint.template
    )


def test_deleting_a_checkpoint_keeps_tasks_with_results(setup, client):
    competition, checkpoint, a, b = setup
    task_a, task_b = a.tasks.get(), b.tasks.get()
    enter(task_a, a.patrols.first(), "3")
    delete = url("checkpoint_delete", competition, checkpoint_pk=checkpoint.pk)
    assert "A" in client.get(delete).context["warning"]
    client.post(delete)
    assert not Checkpoint.objects.exists()
    assert not Task.all_objects.filter(series=None).exists()
    task_a.refresh_from_db()
    assert task_a.checkpoint is None and not task_a.hidden  # A's own task now
    assert not Task.all_objects.filter(pk=task_b.pk).exists()


def test_checkpoint_pages_need_setup_permission(setup, client, member):
    competition, checkpoint, a, b = setup
    client.force_login(member(Role.JUDGE))
    for page in (
        url("checkpoint_list", competition),
        url("checkpoint_create", competition),
        url("checkpoint_edit", competition, checkpoint_pk=checkpoint.pk),
        url("plan", competition),
    ):
        assert client.get(page).status_code == 403
    assert client.post(url("plan", competition), {"series": a.pk, "empty": "1"}).status_code == 403
    assert a.tasks.exists()


# --------------------------------------------------------------------------
# Making checkpoints of existing tasks


@pytest.mark.parametrize("fixture", ["kisa_a", "summa", "keskeyttanyt_0"])
def test_checkpoints_from_existing_tasks_keep_results(client, user, fixture):
    competition = without_checkpoints(
        import_backup(
            DATA / f"{fixture}.xml.gz", name=fixture, slug=fixture.replace("_", "-"), owner=user
        ).competition
    )
    before = all_results(competition)
    client.force_login(user)
    client.post(url("checkpoints_from_tasks", competition))
    competition.refresh_from_db()
    assert all_results(competition) == before
    tasks = Task.objects.filter(series__competition=competition)
    keys = {checkpoints.name_key(t.name) for t in tasks}
    assert competition.checkpoints.count() == len(keys)
    for task in tasks.exclude(checkpoint=None).filter(own_scoring=False):
        assert checkpoints.signature(task) == checkpoints.signature(task.checkpoint.template)
    # saving every checkpoint unchanged changes nothing either
    for checkpoint in competition.checkpoints.all():
        edit = url("checkpoint_edit", competition, checkpoint_pk=checkpoint.pk)
        response = client.post(edit, form_data(client.get(edit)) | {"action": "save"})
        assert response.status_code == 302
    competition.refresh_from_db()
    assert all_results(competition) == before


@pytest.mark.parametrize("fixture", IMPORTABLE)
def test_imported_checkpoints_keep_results_when_saved(client, user, fixture):
    """Old Kipa backups get checkpoints on import; saving each one unchanged
    (which syncs every series following it) keeps the legacy results."""
    report = import_backup(
        DATA / f"{fixture}.xml.gz", name=fixture, slug=fixture.replace("_", "-"), owner=user
    )
    competition = report.competition
    before = all_results(competition)
    tasks = Task.objects.filter(series__competition=competition)
    assert competition.checkpoints.count() == len({checkpoints.name_key(t.name) for t in tasks})
    client.force_login(user)
    for checkpoint in competition.checkpoints.all():
        edit = url("checkpoint_edit", competition, checkpoint_pk=checkpoint.pk)
        response = client.post(edit, form_data(client.get(edit)) | {"action": "save"})
        assert response.status_code == 302
    competition.refresh_from_db()
    assert all_results(competition) == before


def test_checkpoint_definition_is_the_most_common_one(competition):
    series = [
        Series.objects.create(competition=competition, name=n, position=i)
        for i, n in enumerate("ABC")
    ]
    tasks = [add_task(s, "Kartta", 1) for s in series]
    Task.objects.filter(pk=tasks[0].pk).update(formula="a*2")  # A differs
    checkpoints.from_existing_tasks(competition)
    checkpoint = competition.checkpoints.get()
    assert checkpoint.template.formula == "ss"
    assert [t.own_scoring for t in Task.objects.order_by("series__position")] == [
        True,
        False,
        False,
    ]


# --------------------------------------------------------------------------
# Arranging a series


def test_arrange_orders_adds_and_remaps_dropouts_and_tie_breaks(competition):
    series = Series.objects.create(competition=competition, name="A")
    t1, t2, t3 = (add_task(series, f"T{n}", n) for n in (1, 2, 3))
    other = Series.objects.create(competition=competition, name="B")
    add_task(other, "Uusi", 1)
    checkpoints.from_existing_tasks(competition)
    new = Checkpoint.objects.filter(tasks__name="Uusi").distinct().get()
    dropped = Patrol.objects.create(series=series, number=1, name="P", dropped_out_from=2)
    outside = Patrol.objects.create(series=series, number=2, name="Q", outside_from=3)
    series.tie_break_1, series.tie_break_2 = 3, 1
    series.save()

    counts = checkpoints.arrange(
        series, [("task", t3.pk), ("checkpoint", new.pk), ("task", t1.pk), ("task", t2.pk)]
    )
    assert counts == {"added": 1, "hidden": 0, "deleted": 0}
    assert [(t.number, t.name) for t in series.tasks.all()] == [
        (1, "T3"),
        (2, "Uusi"),
        (3, "T1"),
        (4, "T2"),
    ]
    dropped.refresh_from_db()
    outside.refresh_from_db()
    series.refresh_from_db()
    assert dropped.dropped_out_from == 4  # still from T2 on
    assert outside.outside_from == 1  # T3
    assert (series.tie_break_1, series.tie_break_2) == (1, 3)

    # removing T2: dropout moves on to the next remaining task (none: past the end)
    checkpoints.arrange(series, [("task", t3.pk), ("task", t1.pk)])
    dropped.refresh_from_db()
    assert dropped.dropped_out_from == 3
    assert not Task.all_objects.filter(pk=t2.pk).exists()  # no results: deleted


def test_arrange_hides_tasks_with_results_and_shows_them_again(competition):
    series = Series.objects.create(competition=competition, name="A")
    patrol = Patrol.objects.create(series=series, number=1, name="P")
    t1, t2, t3 = (add_task(series, f"T{n}", n) for n in (1, 2, 3))
    checkpoints.from_existing_tasks(competition)
    enter(t2, patrol, "5")
    counts = checkpoints.arrange(series, [("task", t1.pk), ("task", t3.pk)])
    assert counts == {"added": 0, "hidden": 1, "deleted": 0}
    t2.refresh_from_db()
    assert t2.hidden and t2.number == 2  # keeps its place and number
    assert [(t.number, t.name) for t in series.tasks.all()] == [(1, "T1"), (3, "T3")]
    assert len(series_results(series).rows[0].cells) == 2
    # the board sends hidden tasks in their place: the order stays
    checkpoints.arrange(series, [("task", t3.pk), ("task", t2.pk), ("task", t1.pk)])
    assert [(t.number, t.name) for t in Task.all_objects.filter(series=series)] == [
        (1, "T3"),
        (2, "T2"),
        (3, "T1"),
    ]
    # adding its checkpoint again takes the hidden task into use where it is dropped
    checkpoints.arrange(
        series,
        [("checkpoint", t2.checkpoint_id), ("task", t3.pk), ("task", t2.pk), ("task", t1.pk)],
    )
    t2.refresh_from_db()
    assert (t2.hidden, t2.number) == (False, 1)
    assert InputValue.objects.filter(definition__subtask__task=t2).count() == 1


def test_hidden_task_keeps_its_number_and_dropouts_still_work(competition):
    """5, 6, 7 with 6 hidden: the series shows 5 and 7, dropouts by number."""
    series = Series.objects.create(competition=competition, name="A")
    tasks = [add_task(series, f"T{n}", n) for n in (1, 2, 3)]
    Task.objects.update(verified=True)
    patrols = [Patrol.objects.create(series=series, number=n, name=f"P{n}") for n in (1, 2, 3)]
    for task in tasks:
        for patrol in patrols:
            enter(task, patrol, "2")
    patrols[1].dropped_out_from = 3
    patrols[1].save()
    patrols[2].dropped_out_from = 2  # the task that gets hidden
    patrols[2].save()
    checkpoints.set_hidden(tasks[1], True)
    assert [t.number for t in series.tasks.all()] == [1, 3]
    rows = {row.patrol.number: row.cells for row in series_results(series).rows}
    assert rows[1] == [2, 2]
    assert rows[2] == [2, "K"]  # dropped out from task 3
    assert rows[3] == [2, "K"]  # from the hidden task 2 on: task 3 not done either
    # shown again in its place
    checkpoints.set_hidden(tasks[1], False)
    assert [t.number for t in series.tasks.all()] == [1, 2, 3]
    rows = {row.patrol.number: row.cells for row in series_results(series).rows}
    assert rows[2] == [2, 2, "K"]
    assert rows[3] == [2, "K", "K"]


def test_tie_breaks_follow_their_tasks_when_hiding(competition):
    series = Series.objects.create(competition=competition, name="A", tie_break_1=3)
    tasks = [add_task(series, f"T{n}", n) for n in (1, 2, 3)]
    checkpoints.set_hidden(tasks[1], True)
    series.refresh_from_db()
    assert series.tie_break_1 == 2  # T3 is the second task in use
    checkpoints.set_hidden(tasks[1], False)
    series.refresh_from_db()
    assert series.tie_break_1 == 3


def test_arrange_refuses_two_tasks_with_one_name(competition):
    series = Series.objects.create(competition=competition, name="A")
    t1 = add_task(series, "Kartta", 1)
    other = Series.objects.create(competition=competition, name="B")
    add_task(other, "Kartta ", 1)
    checkpoint = checkpoints.create_checkpoint(competition, name="kartta")
    with pytest.raises(checkpoints.Conflict):
        checkpoints.arrange(series, [("task", t1.pk), ("checkpoint", checkpoint.pk)])


# --------------------------------------------------------------------------
# The planner page


def test_plan_page_shows_palette_and_columns(setup, client):
    competition, checkpoint, a, b = setup
    response = client.get(url("plan", competition))
    assert response.status_code == 200
    content = response.content.decode()
    assert f'data-item="c{checkpoint.pk}"' in content
    assert f'data-series="{a.pk}"' in content
    assert "2/2" in content  # in both series
    assert "data-autosave-status" in content


def test_plan_posts_a_whole_order_with_htmx(setup, client):
    competition, checkpoint, a, b = setup
    task = add_task(a, "Kartta", 2)
    first = a.tasks.get(name="Ensiapu")
    response = client.post(
        url("plan", competition),
        {"series": a.pk, "item": [f"t{task.pk}", f"t{first.pk}"]},
        HTTP_HX_REQUEST="true",
    )
    assert response.templates[0].name == "competitions/_plan_board.html"
    assert [t.name for t in a.tasks.all()] == ["Kartta", "Ensiapu"]
    response = client.post(
        url("plan", competition), {"series": a.pk, "empty": "1"}, HTTP_HX_REQUEST="true"
    )
    assert not a.tasks.exists()


def test_plan_buttons_work_without_javascript(setup, client):
    competition, checkpoint, a, b = setup
    task = add_task(a, "Kartta", 2)
    plan = url("plan", competition)
    assert client.post(plan, {"series": a.pk, "task": task.pk, "move": "up"}).status_code == 302
    assert [t.name for t in a.tasks.all()] == ["Kartta", "Ensiapu"]
    client.post(plan, {"series": a.pk, "task": task.pk, "move": "down"})
    assert [t.name for t in a.tasks.all()] == ["Ensiapu", "Kartta"]
    enter(task, a.patrols.first(), "1")
    client.post(plan, {"series": a.pk, "task": task.pk, "move": "remove"})
    task.refresh_from_db()
    assert task.hidden
    client.post(plan, {"series": a.pk, "task": task.pk, "move": "show"})
    task.refresh_from_db()
    assert not task.hidden and task.number == 2


def test_plan_shows_errors(setup, client):
    competition, checkpoint, a, b = setup
    response = client.post(
        url("plan", competition), {"series": a.pk, "item": ["x1"]}, HTTP_HX_REQUEST="true"
    )
    assert "message-error" in response.content.decode()
    response = client.post(
        url("plan", competition), {"series": a.pk, "item": ["t999999"]}, HTTP_HX_REQUEST="true"
    )
    assert "message-error" in response.content.decode()
    assert a.tasks.exists()


def test_a_series_task_from_another_series_is_refused(setup, client):
    competition, checkpoint, a, b = setup
    task_b = b.tasks.get()
    client.post(url("plan", competition), {"series": a.pk, "item": [f"t{task_b.pk}"]})
    assert b.tasks.get() == task_b
    assert a.tasks.exists()


def test_hidden_checkpoint_task_is_not_offered_for_adding(setup, client):
    competition, checkpoint, a, b = setup
    task = a.tasks.get()
    enter(task, a.patrols.first(), "1")
    client.post(url("plan", competition), {"series": a.pk, "task": task.pk, "move": "remove"})
    task.refresh_from_db()
    assert task.hidden
    columns = {c["series"]: c for c in client.get(url("plan", competition)).context["columns"]}
    assert checkpoint not in columns[a]["addable"]  # taken into use with its own button
    content = client.get(url("plan", competition)).content.decode()
    assert f'data-item="t{task.pk}" data-checkpoint="{checkpoint.pk}"' in content


def test_checkpoint_list_queries_do_not_grow_with_checkpoints(client, user):
    """kisa_b (25 checkpoints) took 237 queries: three per sub-task shown."""
    from django.db import connection
    from django.test.utils import CaptureQueriesContext

    competition = import_backup(DATA / "kisa_b.xml.gz", name="B", slug="b", owner=user).competition
    assert competition.checkpoints.count() > 20
    client.force_login(user)
    with CaptureQueriesContext(connection) as queries:
        assert client.get(url("checkpoint_list", competition)).status_code == 200
    assert len(queries) < 30
