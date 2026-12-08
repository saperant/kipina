from decimal import Decimal
from pathlib import Path

import pytest
from django.contrib.auth import get_user_model
from django.urls import reverse
from django.utils import translation

from competitions import entry, entry_views
from competitions.importer import import_backup
from competitions.models import AccessCode, InputDefinition, InputValue, Membership, Role
from competitions.results import series_results

DATA = Path(__file__).resolve().parents[2] / "scoring" / "tests" / "data" / "fixtures"


# --- Parsing and display -------------------------------------------------------


@pytest.mark.parametrize(
    ("kind", "typed", "stored"),
    [
        ("piste", "4,5", "4.5"),
        ("piste", " 4.50 ", "4.50"),
        ("piste", "7", "7"),
        ("piste", "7.0", "7"),
        ("piste", "-2", "-2"),
        ("piste", "H", "h"),
        ("piste", "e", "e"),
        ("piste", "KESK", "kesk"),
        ("piste", "", None),
        ("aika", "1:02:03", "3723"),
        ("aika", "0:05", "300"),
        ("aika", "12.30.00", "45000"),
        ("aika", "1,5", "3900"),  # a comma separates like a dot: 1:05:00
        ("aika", "1.5", "3900"),
        ("aika", "12,30,15", "45015"),
        ("piste", "1 000", "1000"),
        ("piste", "1\u00a0000,5", "1000.5"),
        ("piste", "1e3", "1000"),
        ("piste", "0.0000000001", "0.0000000001"),
        ("piste", "999999999999999", "999999999999999"),
        ("aika", "3723", "3723"),
        ("aika", "h", "h"),
        ("aika", " H ", "h"),
        ("aika", "e", "e"),
    ],
)
def test_parse(kind, typed, stored):
    assert entry.parse(kind, typed) == stored


@pytest.mark.parametrize(
    ("kind", "typed"),
    [
        ("piste", "abc"),
        ("piste", "nan"),
        ("piste", "Infinity"),
        ("aika", "1:75:00"),
        ("aika", "hylätty"),
        # too large or too precise: a typo, and a million-digit value or an overflow
        ("piste", "1e15"),
        ("piste", "1e999999"),
        ("piste", "1e9999999999"),
        ("piste", "1e-999999"),
        ("piste", "0.00000000001"),
        ("piste", "1.1" + "0" * 300),  # too long to store (PostgreSQL: varchar(255))
        ("aika", "1e400"),
    ],
)
def test_parse_rejects(kind, typed):
    with pytest.raises(entry.InvalidValue):
        entry.parse(kind, typed)


def test_display():
    with translation.override("fi"):
        assert entry.display("piste", "4.5") == "4,5"
        assert entry.display("piste", "37260.0") == "37260"
        assert entry.display("aika", "3723") == "1:02:03"
        assert entry.display("aika", "h") == "h"
        assert entry.display("piste", None) == ""
        # imported values that entry would refuse are shown as stored, not a crash
        assert entry.display("piste", "1e40") == "1e40"
        assert entry.display("piste", "NaN") == "NaN"
        assert entry.display("aika", "1e40").endswith(":46:40")


def test_double_entry_compares_decoded_values():
    assert not entry.differs("37260.0", "37260")
    assert not entry.differs("4.5", None)
    assert entry.differs("4.5", "4.6")
    assert entry.differs("4.5", "h")


# --- Views ---------------------------------------------------------------------


@pytest.fixture
def setup(db, user):
    competition = import_backup(DATA / "summa.xml.gz", name="S", slug="s", owner=user).competition
    task = competition.series.get().tasks.get()
    patrol = task.series.patrols.first()
    definition = task.subtasks.first().inputs.first()
    return competition, task, patrol, definition


def cell_url(competition, task, patrol, definition):
    return reverse(
        "competitions:save_cell",
        kwargs={
            "slug": competition.slug,
            "task_pk": task.pk,
            "patrol_pk": patrol.pk,
            "definition_pk": definition.pk,
        },
    )


def post_cell(client, competition, task, patrol, definition, value, original=None, mode="value"):
    key = f"{patrol.pk}-{definition.pk}"
    if original is None:
        row = InputValue.objects.filter(patrol=patrol, definition=definition).first()
        original = (getattr(row, mode) if row else None) or ""
    return client.post(
        cell_url(competition, task, patrol, definition),
        {f"c-{key}": value, f"o-{key}": original, "mode": mode},
        headers={"HX-Request": "true"},
    )


@pytest.mark.django_db
def test_entry_pages_render(client, user, setup):
    competition, task, *_ = setup
    client.force_login(user)
    assert (
        client.get(
            reverse("competitions:entry_index", kwargs={"slug": competition.slug})
        ).status_code
        == 200
    )
    page = client.get(
        reverse("competitions:task_entry", kwargs={"slug": competition.slug, "task_pk": task.pk})
    )
    assert page.status_code == 200
    assert b"data-grid" in page.content
    assert b"data-autosave-status" in page.content


@pytest.mark.django_db
def test_save_cell_updates_value_and_score(client, user, setup):
    competition, task, patrol, definition = setup
    client.force_login(user)
    response = post_cell(client, competition, task, patrol, definition, "2,5")
    assert response.status_code == 200
    row = InputValue.objects.get(patrol=patrol, definition=definition)
    assert row.value == "2.5"
    assert row.entered_by == user
    assert f'id="score-{patrol.pk}"' in response.content.decode()
    competition.refresh_from_db()
    task.series.competition = competition
    scores = {r.patrol.id: r.cells[0] for r in series_results(task.series).rows}
    # summa scores the sum over all patrols: 1 + 1 + 1 → 2.5 + 1 + 1
    assert scores[patrol.pk] == Decimal("4.5")


@pytest.mark.django_db
def test_invalid_value_is_not_saved(client, user, setup):
    competition, task, patrol, definition = setup
    client.force_login(user)
    before = InputValue.objects.get(patrol=patrol, definition=definition).value
    response = post_cell(client, competition, task, patrol, definition, "abc")
    assert 'aria-invalid="true"' in response.content.decode()
    assert InputValue.objects.get(patrol=patrol, definition=definition).value == before


@pytest.mark.django_db
def test_conflicting_change_is_refused(client, user, setup):
    competition, task, patrol, definition = setup
    client.force_login(user)
    InputValue.objects.filter(patrol=patrol, definition=definition).update(value="9")
    response = post_cell(client, competition, task, patrol, definition, "5", original="1")
    assert "cell-conflict" in response.content.decode()
    assert InputValue.objects.get(patrol=patrol, definition=definition).value == "9"


@pytest.mark.django_db
def test_clearing_both_entries_deletes_the_row(client, user, setup):
    competition, task, patrol, definition = setup
    client.force_login(user)
    post_cell(client, competition, task, patrol, definition, "")
    assert not InputValue.objects.filter(patrol=patrol, definition=definition).exists()


@pytest.mark.django_db
def test_second_entry_is_stored_separately_and_mismatch_shown(client, user, setup):
    competition, task, patrol, definition = setup
    client.force_login(user)
    post_cell(client, competition, task, patrol, definition, "1", mode="value")
    response = post_cell(client, competition, task, patrol, definition, "2", mode="verification")
    row = InputValue.objects.get(patrol=patrol, definition=definition)
    assert (row.value, row.verification) == ("1", "2")
    assert "cell-mismatch" in response.content.decode()
    page = client.get(
        reverse("competitions:task_entry", kwargs={"slug": competition.slug, "task_pk": task.pk}),
        {"mode": "verification"},
    )
    assert page.context["mismatches"] == 1


@pytest.mark.django_db
def test_form_fallback_saves_all_cells(client, user, setup):
    competition, task, patrol, definition = setup
    client.force_login(user)
    key = f"{patrol.pk}-{definition.pk}"
    url = reverse("competitions:task_entry", kwargs={"slug": competition.slug, "task_pk": task.pk})
    current = InputValue.objects.get(patrol=patrol, definition=definition).value
    response = client.post(url, {f"c-{key}": "8", f"o-{key}": current, "mode": "value"})
    assert response.status_code == 302
    assert InputValue.objects.get(patrol=patrol, definition=definition).value == "8"


@pytest.mark.django_db
def test_judge_with_access_code_can_enter(client, setup):
    competition, task, patrol, definition = setup
    code_obj, code = AccessCode.create(competition=competition, label="Rasti", role=Role.JUDGE)
    client.post(reverse("competitions:redeem_code"), {"code": code})
    post_cell(client, competition, task, patrol, definition, "6")
    row = InputValue.objects.get(patrol=patrol, definition=definition)
    assert (row.value, row.entered_with_code, row.entered_by) == ("6", code_obj, None)


@pytest.mark.django_db
def test_viewer_cannot_enter(client, setup):
    competition, task, patrol, definition = setup
    viewer = get_user_model().objects.create_user("v", password="x")
    Membership.objects.create(competition=competition, user=viewer, role=Role.VIEWER)
    client.force_login(viewer)
    assert post_cell(client, competition, task, patrol, definition, "6").status_code == 403


@pytest.mark.django_db
def test_toggle_verified_needs_setup_permission(client, user, setup):
    competition, task, *_ = setup
    url = reverse(
        "competitions:toggle_verified", kwargs={"slug": competition.slug, "task_pk": task.pk}
    )
    judge = get_user_model().objects.create_user("j", password="x")
    Membership.objects.create(competition=competition, user=judge, role=Role.JUDGE)
    client.force_login(judge)
    assert client.post(url).status_code == 403
    client.force_login(user)
    was = task.verified
    client.post(url)
    task.refresh_from_db()
    assert task.verified is not was


@pytest.mark.django_db
def test_cell_of_other_series_is_404(client, user, setup):
    competition, task, patrol, definition = setup
    other = import_backup(DATA / "jarjestys.xml.gz", name="J", slug="j", owner=user).competition
    other_patrol = other.series.first().patrols.first()
    client.force_login(user)
    assert (
        post_cell(client, competition, task, other_patrol, definition, "1", original="").status_code
        == 404
    )


@pytest.fixture
def two_tasks(db, user):
    competition = import_backup(
        DATA / "tehtavan_kaava.xml.gz", name="T", slug="t", owner=user
    ).competition
    tasks = list(competition.series.first().tasks.all())
    return competition, tasks


@pytest.mark.django_db
def test_task_scoped_code_enters_only_its_task(client, two_tasks):
    competition, tasks = two_tasks
    code_obj, code = AccessCode.create(competition=competition, label="Rasti 1")
    code_obj.set_tasks([tasks[0]])
    response = client.post(reverse("competitions:redeem_code"), {"code": code})
    # A single-task code goes straight to that task's grid.
    assert response.url == reverse(
        "competitions:task_entry", kwargs={"slug": competition.slug, "task_pk": tasks[0].pk}
    )
    ok = reverse(
        "competitions:task_entry", kwargs={"slug": competition.slug, "task_pk": tasks[0].pk}
    )
    other = reverse(
        "competitions:task_entry", kwargs={"slug": competition.slug, "task_pk": tasks[1].pk}
    )
    assert client.get(ok).status_code == 200
    assert client.get(other).status_code == 403
    patrol = tasks[1].series.patrols.first()
    definition = tasks[1].subtasks.first().inputs.first()
    assert post_cell(client, competition, tasks[1], patrol, definition, "1").status_code == 403
    index = client.get(reverse("competitions:entry_index", kwargs={"slug": competition.slug}))
    listed = [item.task for column in index.context["columns"] for item in column["tasks"]]
    assert listed == [tasks[0]]


@pytest.mark.django_db
def test_members_are_not_limited_by_codes(client, user, two_tasks):
    competition, tasks = two_tasks
    code_obj, code = AccessCode.create(competition=competition, label="Rasti 1")
    code_obj.set_tasks([tasks[0]])
    client.force_login(user)
    client.post(reverse("competitions:redeem_code"), {"code": code})
    other = reverse(
        "competitions:task_entry", kwargs={"slug": competition.slug, "task_pk": tasks[1].pk}
    )
    assert client.get(other).status_code == 200


@pytest.mark.django_db
def test_create_task_scoped_code(client, user, two_tasks):
    competition, tasks = two_tasks
    client.force_login(user)
    client.post(
        reverse("competitions:access_codes", kwargs={"slug": competition.slug}),
        {"label": "Rasti 2", "role": "judge", "tasks": [tasks[1].pk]},
    )
    assert list(AccessCode.objects.get(label="Rasti 2").tasks.all()) == [tasks[1]]


@pytest.mark.django_db
def test_dropped_out_patrol_cells_are_read_only(client, user, setup):
    competition, task, patrol, definition = setup
    patrol.dropped_out_from = task.number
    patrol.save()
    client.force_login(user)
    page = client.get(
        reverse("competitions:task_entry", kwargs={"slug": competition.slug, "task_pk": task.pk})
    )
    row = next(r for r in page.context["grid"] if r["patrol"] == patrol)
    assert row["dropped"]
    assert 'value="kesk" disabled' in page.content.decode()
    before = InputValue.objects.filter(patrol=patrol, definition=definition).first()
    response = post_cell(client, competition, task, patrol, definition, "5")
    assert "cell-invalid" in response.content.decode()
    after = InputValue.objects.filter(patrol=patrol, definition=definition).first()
    assert (before and before.value) == (after and after.value)


@pytest.mark.django_db
def test_time_cell_takes_h_and_opens_a_letter_keyboard(client, user, setup):
    competition, task, patrol, definition = setup
    InputDefinition.objects.filter(pk=definition.pk).update(kind="aika")
    definition.refresh_from_db()
    client.force_login(user)
    response = post_cell(client, competition, task, patrol, definition, "h")
    assert response.status_code == 200
    assert InputValue.objects.get(patrol=patrol, definition=definition).value == "h"
    page = client.get(
        reverse("competitions:task_entry", kwargs={"slug": competition.slug, "task_pk": task.pk})
    ).content.decode()
    name = f'name="c-{patrol.pk}-{definition.pk}"'
    cell = page[page.index(name) : page.index(name) + 400]
    assert 'inputmode="text"' in cell


@pytest.fixture
def kisa_a(db, user):
    """Oranssi's patrols have values in all 16 tasks."""
    competition = import_backup(DATA / "kisa_a.xml.gz", name="J", slug="j", owner=user).competition
    series = competition.series.get(name="Oranssi")
    patrol = series.patrols.get(number=101)
    return competition, series, patrol


def _task_input(series, number):
    task = series.tasks.get(number=number)
    return task, InputDefinition.objects.filter(subtask__task=task).order_by("pk").first()


@pytest.mark.django_db
def test_kesk_marks_the_patrol_dropped_out_from_that_task(client, user, kisa_a):
    competition, series, patrol = kisa_a
    later = InputValue.objects.filter(patrol=patrol, definition__subtask__task__number__gt=5)
    later_values = list(later.values_list("pk", "value"))
    assert later_values  # later tasks already have points
    task, definition = _task_input(series, 5)
    client.force_login(user)
    response = post_cell(client, competition, task, patrol, definition, "kesk")
    patrol.refresh_from_db()
    assert patrol.dropped_out_from == 5
    with translation.override(response.headers["Content-Language"]):
        assert entry_views._dropped_out_text(patrol, task) in response.content.decode()
    assert list(later.values_list("pk", "value")) == later_values  # kept, shown as K
    competition.refresh_from_db()
    row = next(r for r in series_results(series).rows if r.patrol.id == patrol.pk)
    assert row.group == "keskeyttanyt"
    assert [str(c) for c in row.cells[4:]] == ["K"] * (len(row.cells) - 4)


@pytest.mark.django_db
def test_kesk_moves_a_later_dropout_earlier_but_not_later(client, user, kisa_a):
    competition, series, patrol = kisa_a
    patrol.dropped_out_from = 8
    patrol.save()
    client.force_login(user)
    task, definition = _task_input(series, 5)
    post_cell(client, competition, task, patrol, definition, "kesk")
    patrol.refresh_from_db()
    assert patrol.dropped_out_from == 5
    # a cell of an earlier task with kesk only moves it earlier
    task, definition = _task_input(series, 3)
    post_cell(client, competition, task, patrol, definition, "kesk")
    patrol.refresh_from_db()
    assert patrol.dropped_out_from == 3


@pytest.mark.django_db
def test_grid_save_with_a_row_of_kesk(client, user, kisa_a):
    competition, series, patrol = kisa_a
    task = series.tasks.get(number=5)
    definitions = list(InputDefinition.objects.filter(subtask__task=task))
    assert len(definitions) > 1
    data = {}
    for definition in definitions:
        key = f"{patrol.pk}-{definition.pk}"
        row = InputValue.objects.filter(patrol=patrol, definition=definition).first()
        data[f"c-{key}"] = "kesk"
        data[f"o-{key}"] = (row.value if row else None) or ""
    client.force_login(user)
    url = reverse("competitions:task_entry", kwargs={"slug": competition.slug, "task_pk": task.pk})
    response = client.post(url, data, follow=True)
    patrol.refresh_from_db()
    assert patrol.dropped_out_from == 5
    levels = [m.level_tag for m in response.context["messages"]]
    assert "error" not in levels and "warning" in levels


def changes_url(competition, task, since, mode="value"):
    kwargs = {"slug": competition.slug, "task_pk": task.pk}
    url = reverse("competitions:entry_changes", kwargs=kwargs)
    return f"{url}?mode={mode}&since={since}"


@pytest.mark.django_db
def test_changes_are_empty_until_the_data_changes(client, user, setup):
    competition, task, patrol, definition = setup
    client.force_login(user)
    competition.refresh_from_db()
    assert client.get(changes_url(competition, task, competition.data_version)).status_code == 204
    since = competition.data_version
    InputValue.objects.update_or_create(
        patrol=patrol, definition=definition, defaults={"value": "7"}
    )  # someone else saves (signals bump the version)
    response = client.get(changes_url(competition, task, since))
    assert response.status_code == 200
    html = response.content.decode()
    competition.refresh_from_db()
    assert f"since={competition.data_version}" in html  # the next poll asks from here
    cell = f'id="cell-{patrol.pk}-{definition.pk}" hx-swap-oob="true"'
    assert cell in html
    assert f'name="c-{patrol.pk}-{definition.pk}" value="7"' in html
    assert f'id="score-{patrol.pk}"' in html


@pytest.mark.django_db
def test_entry_page_polls_for_changes(client, user, setup):
    competition, task, *_ = setup
    client.force_login(user)
    page = client.get(
        reverse("competitions:task_entry", kwargs={"slug": competition.slug, "task_pk": task.pk})
    ).content.decode()
    assert 'id="entry-sync"' in page and "every 5s" in page


@pytest.mark.django_db
def test_entry_index_has_series_as_columns(client, user, kisa_a):
    competition, *_ = kisa_a
    client.force_login(user)
    page = client.get(reverse("competitions:entry_index", kwargs={"slug": competition.slug}))
    columns = page.context["columns"]
    assert [c["series"].name for c in columns] == ["Oranssi", "Vihreä"]
    rows = page.context["rows"]
    assert len(rows) == 16
    # row i has every series' task number i + 1, each a link to its entry page
    assert [[item.task.number for item in row] for row in rows] == [[i, i] for i in range(1, 17)]
    content = page.content.decode()
    first = rows[0][1].task
    assert (
        reverse("competitions:task_entry", kwargs={"slug": competition.slug, "task_pk": first.pk})
        in content
    )


@pytest.mark.django_db
def test_kesk_in_second_entry_does_not_mark_the_patrol_dropped_out(client, user, setup):
    """Points come from the first entry; a second-entry kesk is only a mismatch."""
    competition, task, patrol, definition = setup
    client.force_login(user)
    post_cell(client, competition, task, patrol, definition, "1", mode="value")
    post_cell(client, competition, task, patrol, definition, "kesk", mode="verification")
    patrol.refresh_from_db()
    assert patrol.dropped_out_from is None
    post_cell(client, competition, task, patrol, definition, "kesk", original="1", mode="value")
    patrol.refresh_from_db()
    assert patrol.dropped_out_from == task.number


@pytest.mark.django_db
def test_anonymous_htmx_request_is_sent_to_login_as_a_whole_page(client, setup):
    """Without this, htmx swapped the login page into the cell."""
    competition, task, patrol, definition = setup
    response = client.post(
        cell_url(competition, task, patrol, definition),
        {"value": "1"},
        headers={"HX-Request": "true", "HX-Current-URL": "http://testserver/c/s/entry/?x=1"},
    )
    assert response.status_code == 204
    assert response["HX-Redirect"].startswith("/accounts/login/?next=")
    assert response["HX-Redirect"].endswith("next=/c/s/entry/%3Fx%3D1")
    assert "testserver" not in response["HX-Redirect"]


@pytest.mark.django_db
def test_each_entry_keeps_its_own_author_and_both_are_shown(client, user, setup):
    """The second entry used to overwrite who made the first."""
    competition, task, patrol, definition = setup
    client.force_login(user)
    post_cell(client, competition, task, patrol, definition, "7.5")
    client.logout()
    code_obj, code = AccessCode.create(competition=competition, label="Rasti 7", role=Role.JUDGE)
    client.post(reverse("competitions:redeem_code"), {"code": code})
    post_cell(client, competition, task, patrol, definition, "2", mode="verification")
    row = InputValue.objects.get(patrol=patrol, definition=definition)
    assert (row.entered_by, row.entered_with_code) == (user, None)
    assert (row.verified_by, row.verified_with_code) == (None, code_obj)
    assert row.author("value") == "alice"
    assert "Rasti 7" in row.author("verification")

    url = reverse(
        "competitions:task_authors", kwargs={"slug": competition.slug, "task_pk": task.pk}
    )
    page = client.get(url)
    assert page.status_code == 200
    html = page.content.decode()
    assert "alice" in html and "Rasti 7" in html and "authors-mismatch" in html
    client.logout()
    assert client.get(url).status_code == 302  # needs entry rights


@pytest.mark.django_db
def test_migration_splits_authors_from_the_audit_trail(client, user, make_user, setup):
    import importlib

    from django.apps import apps

    competition, task, patrol, definition = setup
    second = make_user("bob")
    Membership.objects.create(competition=competition, user=second, role=Role.JUDGE)
    client.force_login(user)
    post_cell(client, competition, task, patrol, definition, "7.5")
    client.force_login(second)
    post_cell(client, competition, task, patrol, definition, "2", mode="verification")
    # as before the split: one author field, holding whoever saved last
    InputValue.objects.filter(patrol=patrol, definition=definition).update(
        entered_by=second, verified_by=None
    )
    migration = importlib.import_module(
        "competitions.migrations.0017_input_value_second_entry_author"
    )
    migration.split_authors(apps, None)
    row = InputValue.objects.get(patrol=patrol, definition=definition)
    assert (row.entered_by, row.verified_by) == (user, second)
