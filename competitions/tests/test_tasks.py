from pathlib import Path

import pytest
from django.urls import reverse

from competitions import task_editor as te
from competitions.importer import import_backup
from competitions.models import InputValue, Role, Series, Task
from competitions.results import series_results

pytestmark = pytest.mark.django_db

DATA = Path(__file__).resolve().parents[2] / "scoring" / "tests" / "data" / "fixtures"
SLOW = {"kisa_b", "paska"}  # biggest, and deliberately broken
FIXTURES = sorted(
    p.name.removesuffix(".xml.gz")
    for p in DATA.glob("*.xml.gz")
    if p.name.removesuffix(".xml.gz") not in SLOW
)


def without_checkpoints(competition):
    """Undo the checkpoints an old Kipa import makes: every task is the series' own."""
    Task.all_objects.filter(checkpoint__competition=competition, series=None).delete()
    competition.checkpoints.all().delete()
    Task.all_objects.filter(series__competition=competition).update(own_scoring=False)
    return competition


def form_data(response):
    """The POST data a browser would send for the editor as rendered."""
    data = {"subtask_count": len(response.context["blocks"])}
    forms = [response.context["form"]]
    for i, block in enumerate(response.context["blocks"]):
        forms.append(block["form"])
        forms.extend(block["inputs"])
        forms.extend(block["time_inputs"])
        data[f"s{i}-input_count"] = len(block["inputs"])
    for form in forms:
        for field in form:
            value = field.value()
            if isinstance(value, bool):
                if value:
                    data[field.html_name] = "on"
            else:
                data[field.html_name] = "" if value is None else value
    return data


def edit_url(competition, task):
    return reverse("competitions:task_edit", kwargs={"slug": competition.slug, "task_pk": task.pk})


def create_url(competition, series):
    return reverse(
        "competitions:task_create", kwargs={"slug": competition.slug, "series_pk": series.pk}
    )


def all_results(competition):
    return {
        s.pk: [(r.patrol.id, r.placement, r.total, r.cells) for r in series_results(s).rows]
        for s in Series.objects.filter(competition=competition)
    }


@pytest.mark.parametrize("fixture", FIXTURES)
def test_saving_every_task_unchanged_keeps_results(client, user, fixture):
    """Like old Kipa's re-save test: the editor must round-trip every task."""
    competition = without_checkpoints(
        import_backup(
            DATA / f"{fixture}.xml.gz", name=fixture, slug=fixture.replace("_", "-"), owner=user
        ).competition
    )
    before = all_results(competition)
    client.force_login(user)
    for task in Task.objects.filter(series__competition=competition):
        page = client.get(edit_url(competition, task))
        data = form_data(page) | {"action": "save"}
        response = client.post(edit_url(competition, task), data)
        assert response.status_code == 302, (task, _errors(response))
    competition.refresh_from_db()
    assert all_results(competition) == before


def _errors(response):
    if not response.context:
        return None
    blocks = [b["errors"] for b in response.context["blocks"]]
    messages = [str(m) for m in response.context["messages"]]
    return response.context["form"].errors, blocks, messages


@pytest.fixture
def kisa_a(user):
    return without_checkpoints(
        import_backup(DATA / "kisa_a.xml.gz", name="Kisa A", slug="kisa_a", owner=user).competition
    )


def new_task_data(**subtask):
    data = {
        "number": "20",
        "name": "Uusi tehtava",
        "short_name": "",
        "max_points": "",
        "formula": "ss",
        "instructions_url": "",
        "subtask_count": "1",
        "s0-input_count": "2",
        "s0-kind": "kp",
        "s0-best_mode": "max",
        "s0-zero_mode": "median",
        "s0-zero_factor": "1.5",
        "s0-i0-label": "Pisteet",
        "s0-i0-kind": "piste",
        "s0-i1-label": "",
        "s0-i1-kind": "piste",
        "action": "save",
    }
    data.update({f"s0-{k}": v for k, v in subtask.items()})
    return data


def test_create_points_task(client, user, kisa_a):
    series = kisa_a.series.first()
    client.force_login(user)
    response = client.post(create_url(kisa_a, series), new_task_data())
    assert response.status_code == 302
    task = series.tasks.get(name="Uusi tehtava")
    subtask = task.subtasks.get()
    assert (subtask.name, subtask.kind, subtask.formula) == ("a", "kp", "a")
    assert [(i.name, i.kind, i.label) for i in subtask.inputs.all()] == [("a", "piste", "Pisteet")]


def test_create_time_task_stores_seconds(client, user, kisa_a):
    series = kisa_a.series.first()
    client.force_login(user)
    data = new_task_data(
        kind="ka",
        points="10",
        best_mode="fixed",
        best_value="0:05:00",
        zero_mode="fixed",
        zero_value="0:00:00",
    )
    assert client.post(create_url(kisa_a, series), data).status_code == 302
    subtask = series.tasks.get(name="Uusi tehtava").subtasks.get()
    params = {p.name: p.value for p in subtask.parameters.all()}
    assert subtask.formula == te.STANDARD_TEMPLATE
    assert params["parhaan_kaava"] == "300"
    assert params["parhaan_haku"] == ""
    assert params["nollan_kaava"] == "0"
    assert params["tapa"] == ""
    assert params["jaettavat"] == "10"
    assert params["vartion_kaava"] == "a"
    assert [p.name for p in subtask.parameters.all()] == list(te.STANDARD_PARAMETERS)
    assert subtask.inputs.get().kind == "aika"


def test_interval_task_has_two_time_inputs(client, user, kisa_a):
    series = kisa_a.series.first()
    client.force_login(user)
    data = new_task_data(kind="ala", points="5", best_mode="min", zero_factor="1,5")
    data["s0-i1-label"] = "Loppu"
    assert client.post(create_url(kisa_a, series), data).status_code == 302
    subtask = series.tasks.get(name="Uusi tehtava").subtasks.get()
    assert [(i.name, i.kind) for i in subtask.inputs.all()] == [("a", "aika"), ("b", "aika")]
    params = {p.name: p.value for p in subtask.parameters.all()}
    assert params["vartion_kaava"] == "aikavali(a,b)"
    assert params["nollan_kerroin"] == "1.5"


def test_performance_formula_may_be_empty_with_one_input(client, user, kisa_a):
    """Sock weight: one number, the smallest wins; no formula needs writing."""
    series = kisa_a.series.first()
    client.force_login(user)
    data = new_task_data(kind="vk", points="2", best_mode="min", zero_factor="0,5", formula="")
    data["s0-i0-label"] = "Sukan paino"
    assert client.post(create_url(kisa_a, series), data).status_code == 302
    params = dict(
        series.tasks.get(name="Uusi tehtava").subtasks.get().parameters.values_list("name", "value")
    )
    assert params["vartion_kaava"] == "a"
    data["s0-i1-label"] = "Toinen"
    data["name"] = "Kaksi syotetta"
    response = client.post(create_url(kisa_a, series), data)
    assert response.status_code == 200
    assert "Kirjoita suorituskaava." in response.content.decode()


def test_preview_does_not_save(client, user, kisa_a):
    series = kisa_a.series.first()
    client.force_login(user)
    data = new_task_data() | {"action": "preview"}
    response = client.post(create_url(kisa_a, series), data)
    assert response.status_code == 200
    assert len(response.context["previews"][0]["rows"]) == series.patrols.count()
    assert not series.tasks.filter(name="Uusi tehtava").exists()


def test_preview_shows_changed_points(client, user, kisa_a):
    client.force_login(user)
    for task in Task.objects.filter(series__competition=kisa_a):
        data = form_data(client.get(edit_url(kisa_a, task)))
        standard = [
            i for i in range(data["subtask_count"]) if data[f"s{i}-kind"] in te.STANDARD_KINDS
        ]
        if standard and InputValue.objects.filter(definition__subtask__task=task).exists():
            break
    else:
        pytest.fail("no task to test with")
    data[f"s{standard[0]}-points"] = "100"
    data["action"] = "preview"
    rows = client.post(edit_url(kisa_a, task), data).context["previews"][0]["rows"]
    assert any(current != new for _patrol, current, new in rows)


def test_formula_error_blocks_saving(client, user, kisa_a):
    series = kisa_a.series.first()
    client.force_login(user)
    data = new_task_data(kind="pk", formula="a+*(")
    response = client.post(create_url(kisa_a, series), data)
    assert response.status_code == 200
    assert response.context["form"].non_field_errors()
    assert not series.tasks.filter(name="Uusi tehtava").exists()


def test_missing_points_is_an_error(client, user, kisa_a):
    client.force_login(user)
    data = new_task_data(kind="rp", points="")
    response = client.post(create_url(kisa_a, kisa_a.series.first()), data)
    assert response.status_code == 200
    assert response.context["blocks"][0]["errors"]


def test_duplicate_task_name_is_refused(client, user, kisa_a):
    series = kisa_a.series.first()
    existing = series.tasks.first()
    client.force_login(user)
    data = new_task_data() | {"name": existing.name}
    response = client.post(create_url(kisa_a, series), data)
    assert "name" in response.context["form"].errors


def test_removing_an_input_with_values_needs_confirmation(client, user, kisa_a):
    value = InputValue.objects.filter(patrol__series__competition=kisa_a).first()
    task = value.definition.subtask.task
    client.force_login(user)
    data = form_data(client.get(edit_url(kisa_a, task))) | {"action": "save"}
    data["s0-remove"] = "on"
    if data["subtask_count"] == 1:
        pytest.skip("needs a task with two sub-tasks")
    response = client.post(edit_url(kisa_a, task), data)
    assert response.status_code == 200
    assert response.context["lost"] > 0
    assert task.subtasks.count() == data["subtask_count"]
    data["confirm_delete"] = "1"
    assert client.post(edit_url(kisa_a, task), data).status_code == 302
    assert task.subtasks.count() == data["subtask_count"] - 1


def test_editing_keeps_entered_values(client, user, kisa_a):
    value = InputValue.objects.filter(patrol__series__competition=kisa_a).first()
    task = value.definition.subtask.task
    client.force_login(user)
    data = form_data(client.get(edit_url(kisa_a, task))) | {"action": "save"}
    data["s0-i0-label"] = "Renamed"
    assert client.post(edit_url(kisa_a, task), data).status_code == 302
    assert InputValue.objects.filter(pk=value.pk).exists()


def test_add_buttons_rerender_without_saving(client, user, kisa_a):
    series = kisa_a.series.first()
    client.force_login(user)
    response = client.post(create_url(kisa_a, series), new_task_data() | {"action": "add-subtask"})
    assert len(response.context["blocks"]) == 2
    data = new_task_data(kind="vk") | {"action": "add-inputs-0"}
    response = client.post(create_url(kisa_a, series), data)
    assert len(response.context["blocks"][0]["inputs"]) >= 4
    assert not series.tasks.filter(name="Uusi tehtava").exists()


def test_judges_cannot_edit_tasks(client, kisa_a, make_user):
    judge = make_user("judge")
    kisa_a.memberships.create(user=judge, role=Role.JUDGE)
    client.force_login(judge)
    task = Task.objects.filter(series__competition=kisa_a).first()
    assert client.get(edit_url(kisa_a, task)).status_code == 403
    assert client.get(create_url(kisa_a, task.series)).status_code == 403


def test_copy_tasks_to_another_series(client, user, kisa_a):
    source, target = list(kisa_a.series.all())[:2]
    task = (
        source.tasks.exclude(name__in=list(target.tasks.values_list("name", flat=True))).first()
        or source.tasks.first()
    )
    client.force_login(user)
    url = reverse("competitions:task_copy", kwargs={"slug": kisa_a.slug, "series_pk": target.pk})
    before = target.tasks.count()
    response = client.post(url, {"tasks": [task.pk]})
    assert response.status_code == 302
    copied = target.tasks.count() - before
    if task.name in {t.name for t in target.tasks.all()} and copied == 0:
        return  # same name already there: skipped with a warning
    new = target.tasks.get(name=task.name)
    assert not new.verified
    assert [st.formula for st in new.subtasks.all()] == [st.formula for st in task.subtasks.all()]
    assert not InputValue.objects.filter(definition__subtask__task=new).exists()


def test_delete_task_without_results(client, user, kisa_a):
    series = kisa_a.series.first()
    client.force_login(user)
    client.post(create_url(kisa_a, series), new_task_data())
    task = series.tasks.get(name="Uusi tehtava")
    url = reverse("competitions:task_delete", kwargs={"slug": kisa_a.slug, "task_pk": task.pk})
    assert client.get(url).status_code == 200
    assert client.post(url).status_code == 302
    assert not Task.all_objects.filter(pk=task.pk).exists()


def test_task_with_results_is_hidden_not_deleted(client, user, kisa_a):
    series = kisa_a.series.first()
    task, last = series.tasks.first(), series.tasks.last()
    values = InputValue.objects.filter(definition__subtask__task=task).count()
    assert values
    client.force_login(user)
    url = reverse("competitions:task_delete", kwargs={"slug": kisa_a.slug, "task_pk": task.pk})
    assert client.get(url).context["fields"] == {"hidden": "1"}  # offers hiding
    assert client.post(url).status_code == 302
    task.refresh_from_db()
    assert task.hidden and task.number == 1  # keeps its number
    assert task not in series.tasks.all()  # not in results or entry
    assert InputValue.objects.filter(definition__subtask__task=task).count() == values
    assert series.tasks.first().number == 2  # the others keep theirs
    assert series.tasks.get(pk=last.pk).number == last.number
    # taken into use again in its place
    hidden_url = reverse(
        "competitions:task_hidden", kwargs={"slug": kisa_a.slug, "task_pk": task.pk}
    )
    client.post(hidden_url, {"hidden": "0"})
    task.refresh_from_db()
    assert not task.hidden
    assert task.number == 1


def test_custom_type_round_trips_parameters_exactly():
    class Fake:
        pk = None
        kind = "rp"
        formula = "interpoloi(a,aMax,maxP,nolla_kerroin*nolla)"

    data = te.SubTaskData(
        kind="custom",
        formula=Fake.formula,
        parameters="maxP = 5.0\naMax = suurin(maksimi_kaava)\nnolla = med(nolla_kaava)",
        inputs=[te.InputData(None, "piste", "Tulos")],
    )
    stored = te.to_stored(data, Fake())
    assert stored.kind == "rp"
    assert stored.formula == Fake.formula
    assert stored.parameters == [
        ("maxP", "5.0"),
        ("aMax", "suurin(maksimi_kaava)"),
        ("nolla", "med(nolla_kaava)"),
    ]


def test_parameter_lines_are_validated():
    with pytest.raises(te.Invalid):
        te.parse_parameters("no equals sign")
    with pytest.raises(te.Invalid):
        te.parse_parameters("a = 1\na = 2")
    assert te.parse_parameters("\n x = 1 + 2 \n") == [("x", "1 + 2")]


def test_merged_parameters_keep_order_and_unmanaged():
    stored = te.Stored("rp", "x", [("jaettavat", "5"), ("tapa", "med")], False, [])
    existing = [("old", "1"), ("tapa", "med "), ("jaettavat", "4")]
    assert te.merged_parameters(stored, existing) == [
        ("old", "1"),
        ("tapa", "med "),
        ("jaettavat", "5"),
    ]


def test_deleting_a_task_renumbers_and_dropouts_and_tie_breaks_follow(client, user, kisa_a):
    """A gap left by a deleted task shifted K and the tie-breaks by one task."""
    from competitions.models import JuryOverride

    series = kisa_a.series.first()
    tasks = list(series.tasks.order_by("number"))
    doomed, after = tasks[4], tasks[5]
    InputValue.objects.filter(definition__subtask__task=doomed).delete()
    JuryOverride.objects.filter(task=doomed).delete()
    patrol = series.patrols.first()
    patrol.dropped_out_from = after.number
    patrol.save()
    series.tie_break_1 = 6  # a position among the tasks in use: ``after``
    series.save()
    client.force_login(user)
    url = reverse("competitions:task_delete", kwargs={"slug": kisa_a.slug, "task_pk": doomed.pk})
    assert client.post(url).status_code == 302
    numbers = list(
        Task.all_objects.filter(series=series).order_by("number").values_list("number", flat=True)
    )
    assert numbers == list(range(1, len(tasks)))
    after.refresh_from_db()
    patrol.refresh_from_db()
    series.refresh_from_db()
    assert after.number == 5 and patrol.dropped_out_from == 5 and series.tie_break_1 == 5
    series.competition.refresh_from_db()
    row = next(r for r in series_results(series).rows if r.patrol.id == patrol.pk)
    assert row.cells[3] != "K" and row.cells[4] == "K"


def test_hidden_task_can_be_edited(client, user, kisa_a):
    """Preview needs the task among the calculated ones; a hidden one gave a 500."""
    from competitions import checkpoints

    task = Task.objects.filter(series__competition=kisa_a).first()
    checkpoints.set_hidden(task, True)
    client.force_login(user)
    data = form_data(client.get(edit_url(kisa_a, task)))
    response = client.post(edit_url(kisa_a, task), data | {"action": "preview"})
    assert response.status_code == 200
    assert response.context["previews"][0]["rows"] == []
    assert client.post(edit_url(kisa_a, task), data | {"action": "save"}).status_code == 302


def test_deleting_with_a_hidden_duplicate_name_shows_a_message(client, user, kisa_a):
    from competitions import checkpoints
    from competitions.models import JuryOverride

    series = kisa_a.series.first()
    tasks = list(series.tasks.order_by("number"))
    checkpoints.set_hidden(tasks[0], True)
    Task.objects.filter(pk=tasks[1].pk).update(name=tasks[0].name)  # as old imports may have
    doomed = tasks[2]
    InputValue.objects.filter(definition__subtask__task=doomed).delete()
    JuryOverride.objects.filter(task=doomed).delete()
    client.force_login(user)
    url = reverse("competitions:task_delete", kwargs={"slug": kisa_a.slug, "task_pk": doomed.pk})
    response = client.post(url, follow=True)
    assert response.status_code == 200
    assert Task.objects.filter(pk=doomed.pk).exists()


def test_new_task_name_may_not_repeat_a_hidden_task(client, user, kisa_a):
    from competitions import checkpoints

    series = kisa_a.series.first()
    hidden = series.tasks.first()
    checkpoints.set_hidden(hidden, True)
    client.force_login(user)
    response = client.post(create_url(kisa_a, series), new_task_data() | {"name": hidden.name})
    assert "name" in response.context["form"].errors


def test_short_name_length_is_a_recommendation(client, user, kisa_a):
    """The short name is the results column heading: at most
    SHORT_NAME_RECOMMENDED characters is advised, not enforced."""
    from django.utils import translation

    from competitions.models import SHORT_NAME_RECOMMENDED

    series = kisa_a.series.first()
    client.force_login(user)
    with translation.override("fi"):
        page = client.get(create_url(kisa_a, series)).content.decode()
    assert f'data-recommended-length="{SHORT_NAME_RECOMMENDED}"' in page
    assert f"Suositus enintään {SHORT_NAME_RECOMMENDED} merkkiä" in page
    long = "Pitkä lyhyt nimi"
    assert len(long) > SHORT_NAME_RECOMMENDED
    response = client.post(create_url(kisa_a, series), new_task_data() | {"short_name": long})
    assert response.status_code == 302
    assert series.tasks.get(name="Uusi tehtava").label == long
