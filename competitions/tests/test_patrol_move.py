"""Moving a patrol to another series keeps its number and carries its results."""

from pathlib import Path

import pytest
from django.urls import reverse

from competitions import checkpoints, patrols
from competitions.importer import import_backup
from competitions.models import AuditEntry, InputValue, JuryOverride, Patrol, Task
from competitions.results import series_results

pytestmark = pytest.mark.django_db
DATA = Path(__file__).resolve().parents[2] / "scoring" / "tests" / "data" / "fixtures"


@pytest.fixture
def kisa_a(user):
    """Oranssi and Vihreä visit the same 16 checkpoints (Vihreä scores two its own way)."""
    return import_backup(
        DATA / "kisa_a.xml.gz", name="Kisa A", slug="kisa_a", owner=user
    ).competition


def nth_template(competition, n):
    """The ``n``th task template (an old Kipa import numbers no checkpoints)."""
    return competition.checkpoints.order_by("pk")[n - 1]


def edit_url(competition, patrol):
    return reverse(
        "competitions:patrol_edit", kwargs={"slug": competition.slug, "patrol_pk": patrol.pk}
    )


def post_data(patrol, series, **extra):
    data = {"series": series.pk, "number": patrol.number, "name": patrol.name}
    for name in ("group", "district", "dropped_out_from", "outside_from"):
        value = getattr(patrol, name)
        data[name] = "" if value is None else value
    return data | extra


def values_by_checkpoint(patrol):
    return {
        (v.definition.subtask.task.checkpoint_id, v.definition.subtask.name, v.definition.name): (
            v.value,
            v.verification,
        )
        for v in InputValue.objects.filter(patrol=patrol).select_related(
            "definition__subtask__task"
        )
    }


def test_moved_patrol_keeps_number_and_results(client, user, kisa_a):
    oranssi, vihrea = kisa_a.series.get(name="Oranssi"), kisa_a.series.get(name="Vihreä")
    patrol = oranssi.patrols.get(number=101)
    before = values_by_checkpoint(patrol)
    plan = patrols.plan_move(patrol, vihrea)
    client.force_login(user)
    response = client.post(edit_url(kisa_a, patrol), post_data(patrol, vihrea, confirm_move="1"))
    assert response.status_code == 302
    patrol.refresh_from_db()
    assert (patrol.series, patrol.number) == (vihrea, 101)
    after = values_by_checkpoint(patrol)
    # every moved value is now an input of Vihreä's task at the same checkpoint
    assert len(after) == plan.moved
    assert all(after[key] == before[key] for key in after)
    assert not InputValue.objects.filter(patrol=patrol, definition__subtask__task__series=oranssi)
    kisa_a.refresh_from_db()
    assert patrol.pk in {row.patrol.id for row in series_results(vihrea).rows}
    assert patrol.pk not in {row.patrol.id for row in series_results(oranssi).rows}
    entry = AuditEntry.objects.get(kind=AuditEntry.Kind.MOVE)
    assert (entry.patrol, entry.old, entry.new) == (patrol, "Oranssi", "Vihreä")


def test_results_on_the_same_inputs_all_move(kisa_a):
    oranssi, vihrea = kisa_a.series.get(name="Oranssi"), kisa_a.series.get(name="Vihreä")
    patrol = oranssi.patrols.get(number=101)
    # make Vihreä follow every checkpoint: then all inputs exist there
    for task in Task.all_objects.filter(series=vihrea, own_scoring=True):
        task.own_scoring = False
        checkpoints.sync(task)
    plan = patrols.plan_move(patrol, vihrea)
    assert plan.lost == 0 and plan.moved == patrol.input_values.count()
    patrols.move(plan)
    assert patrol.input_values.filter(definition__subtask__task__series=vihrea).count() == 33


def test_results_without_a_matching_task_need_confirmation(client, user, kisa_a):
    oranssi, vihrea = kisa_a.series.get(name="Oranssi"), kisa_a.series.get(name="Vihreä")
    patrol = oranssi.patrols.get(number=102)
    # Vihreä no longer has the second task template's task
    template = nth_template(kisa_a, 2)
    task = vihrea.tasks.get(checkpoint=template)
    checkpoints.arrange(
        vihrea, [("task", t.pk) for t in vihrea.tasks.order_by("number") if t != task]
    )
    Task.all_objects.filter(pk=task.pk).delete()  # hidden (it had results); remove it entirely
    lost = patrols.plan_move(patrol, vihrea).lost
    of_template = patrol.input_values.filter(definition__subtask__task__checkpoint=template)
    assert lost >= of_template.count() > 0
    count = patrol.input_values.count()
    client.force_login(user)
    response = client.post(edit_url(kisa_a, patrol), post_data(patrol, vihrea))
    assert response.status_code == 200
    assert "confirm_move" in response.context["form"].errors
    assert str(lost) in response.context["form"].fields["confirm_move"].label
    patrol.refresh_from_db()
    assert patrol.series == oranssi and patrol.input_values.count() == count  # nothing changed
    response = client.post(edit_url(kisa_a, patrol), post_data(patrol, vihrea, confirm_move="1"))
    assert response.status_code == 302
    patrol.refresh_from_db()
    assert patrol.series == vihrea
    assert patrol.input_values.count() == count - lost


def test_number_taken_in_the_new_series_is_refused(client, user, kisa_a):
    oranssi, vihrea = kisa_a.series.get(name="Oranssi"), kisa_a.series.get(name="Vihreä")
    patrol = oranssi.patrols.get(number=101)
    Patrol.objects.create(series=vihrea, number=101, name="Toinen")
    client.force_login(user)
    response = client.post(edit_url(kisa_a, patrol), post_data(patrol, vihrea, confirm_move="1"))
    assert "series" in response.context["form"].errors
    patrol.refresh_from_db()
    assert patrol.series == oranssi


def test_dropout_and_jury_follow_the_checkpoint(kisa_a):
    oranssi, vihrea = kisa_a.series.get(name="Oranssi"), kisa_a.series.get(name="Vihreä")
    # Vihreä visits the checkpoints in reverse order
    checkpoints.arrange(vihrea, [("task", t.pk) for t in vihrea.tasks.order_by("-number")])
    patrol = oranssi.patrols.get(number=104)
    patrol.dropped_out_from = 5  # the fifth task template: number 12 in Vihreä
    patrol.save()
    task = oranssi.tasks.get(checkpoint=nth_template(kisa_a, 3))
    JuryOverride.objects.create(patrol=patrol, task=task, points="2")
    plan = patrols.plan_move(patrol, vihrea)
    patrols.move(plan)
    patrol.refresh_from_db()
    assert (
        patrol.dropped_out_from == vihrea.tasks.get(checkpoint=nth_template(kisa_a, 5)).number == 12
    )
    decision = JuryOverride.objects.get(patrol=patrol)
    assert decision.task == vihrea.tasks.get(checkpoint=nth_template(kisa_a, 3))


def test_same_series_is_an_ordinary_edit(client, user, kisa_a):
    oranssi = kisa_a.series.get(name="Oranssi")
    patrol = oranssi.patrols.get(number=101)
    client.force_login(user)
    response = client.post(edit_url(kisa_a, patrol), post_data(patrol, oranssi, name="Uusi"))
    assert response.status_code == 302
    patrol.refresh_from_db()
    assert (patrol.series, patrol.name) == (oranssi, "Uusi")
    assert not AuditEntry.objects.filter(kind=AuditEntry.Kind.MOVE).exists()


def test_new_patrol_form_has_no_series_choice(client, user, kisa_a):
    client.force_login(user)
    series = kisa_a.series.first()
    page = client.get(
        reverse("competitions:patrol_create", kwargs={"slug": kisa_a.slug, "series_pk": series.pk})
    )
    assert "series" not in page.context["form"].fields
