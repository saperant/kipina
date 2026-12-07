"""Judge memberships limited to chosen tasks (docs/access-control.md)."""

import io
from pathlib import Path

import pytest
from django.urls import reverse

from accounts.models import Invitation
from accounts.services import accept_invitation
from competitions.backup import export_xml
from competitions.importer import import_backup, replace_from_backup
from competitions.models import AccessCode, InputValue, Membership, Role, Task
from competitions.results import series_results

pytestmark = pytest.mark.django_db

DATA = Path(__file__).resolve().parents[2] / "scoring" / "tests" / "data" / "fixtures"


@pytest.fixture
def two_tasks(user):
    competition = import_backup(
        DATA / "tehtavan_kaava.xml.gz", name="T", slug="t", owner=user
    ).competition
    tasks = list(competition.series.first().tasks.all())
    assert len(tasks) >= 2
    return competition, tasks


@pytest.fixture
def judge(make_user, two_tasks):
    competition, tasks = two_tasks
    user = make_user("judge")
    membership = Membership.objects.create(competition=competition, user=user, role=Role.JUDGE)
    membership.set_tasks([tasks[0]])
    return user


def entry_url(competition, task):
    return reverse("competitions:task_entry", kwargs={"slug": competition.slug, "task_pk": task.pk})


def post_cell(client, competition, task, value="99"):
    patrol = task.series.patrols.first()
    definition = task.subtasks.first().inputs.first()
    key = f"{patrol.pk}-{definition.pk}"
    row = InputValue.objects.filter(patrol=patrol, definition=definition).first()
    original = (row.value if row else None) or ""
    url = reverse(
        "competitions:save_cell",
        kwargs={
            "slug": competition.slug,
            "task_pk": task.pk,
            "patrol_pk": patrol.pk,
            "definition_pk": definition.pk,
        },
    )
    data = {f"c-{key}": value, f"o-{key}": original, "mode": "value"}
    return client.post(url, data, headers={"HX-Request": "true"})


def listed_tasks(client, competition):
    index = client.get(reverse("competitions:entry_index", kwargs={"slug": competition.slug}))
    return [item.task for column in index.context["columns"] for item in column["tasks"]]


# --- Access -------------------------------------------------------------------


def test_limited_judge_sees_and_enters_only_their_tasks(client, two_tasks, judge):
    competition, tasks = two_tasks
    client.force_login(judge)
    assert client.get(entry_url(competition, tasks[0])).status_code == 200
    assert client.get(entry_url(competition, tasks[1])).status_code == 403
    assert post_cell(client, competition, tasks[1]).status_code == 403
    assert post_cell(client, competition, tasks[0]).status_code == 200
    by_judge = InputValue.objects.filter(entered_by=judge)
    assert {v.definition.subtask.task_id for v in by_judge} == {tasks[0].pk}
    assert listed_tasks(client, competition) == [tasks[0]]
    progress = client.get(reverse("competitions:progress", kwargs={"slug": competition.slug}))
    assert progress.context["enterable"] == {tasks[0].pk}
    jump = client.get(reverse("competitions:jump"), {"competition": competition.slug}).json()
    entry_targets = [t["url"] for t in jump["targets"] if "/enter/" in t["url"]]
    assert entry_url(competition, tasks[1]) not in entry_targets


def test_unlimited_judge_enters_every_task(client, make_user, two_tasks):
    competition, tasks = two_tasks
    user = make_user("judge")
    Membership.objects.create(competition=competition, user=user, role=Role.JUDGE)
    client.force_login(user)
    assert listed_tasks(client, competition) == tasks


def test_deleting_the_tasks_of_a_limit_never_widens_it(client, two_tasks, judge):
    competition, tasks = two_tasks
    tasks[0].delete()
    client.force_login(judge)
    assert listed_tasks(client, competition) == []
    assert client.get(entry_url(competition, tasks[1])).status_code == 403


def test_unlimited_code_lifts_a_members_limit(client, two_tasks, judge):
    competition, tasks = two_tasks
    _code_obj, code = AccessCode.create(competition=competition, label="Kaikki")
    client.force_login(judge)
    client.post(reverse("competitions:redeem_code"), {"code": code})
    assert client.get(entry_url(competition, tasks[1])).status_code == 200


def test_superuser_is_never_limited(client, two_tasks, judge):
    competition, tasks = two_tasks
    judge.is_superuser = True
    judge.save()
    client.force_login(judge)
    assert client.get(entry_url(competition, tasks[1])).status_code == 200


def test_only_judges_are_limited(two_tasks, judge):
    competition, tasks = two_tasks
    membership = Membership.objects.get(user=judge)
    membership.role = Role.ORGANISER
    membership.set_tasks([tasks[0]])
    assert not membership.tasks_limited
    assert membership.task_limit() is None
    assert not membership.tasks.exists()


# --- Members page --------------------------------------------------------------


def members_url(competition):
    return reverse("competitions:members", kwargs={"slug": competition.slug})


def test_add_judge_limited_to_tasks(client, user, make_user, two_tasks):
    competition, tasks = two_tasks
    make_user("bob")
    client.force_login(user)
    client.post(
        members_url(competition), {"identifier": "bob", "role": "judge", "tasks": [tasks[1].pk]}
    )
    membership = Membership.objects.get(competition=competition, user__username="bob")
    assert membership.task_limit() == {tasks[1].pk}
    page = client.get(members_url(competition)).content.decode()
    assert tasks[1].name in page


def test_only_judges_can_be_limited_in_the_add_form(client, user, make_user, two_tasks):
    competition, tasks = two_tasks
    make_user("bob")
    client.force_login(user)
    response = client.post(
        members_url(competition), {"identifier": "bob", "role": "viewer", "tasks": [tasks[1].pk]}
    )
    assert response.status_code == 200
    assert "tasks" in response.context["form"].errors
    assert not Membership.objects.filter(user__username="bob").exists()


def test_changing_the_role_removes_the_limit(client, user, two_tasks, judge):
    competition, _tasks = two_tasks
    membership = Membership.objects.get(user=judge)
    client.force_login(user)
    client.post(
        reverse(
            "competitions:member_change_role",
            kwargs={"slug": competition.slug, "pk": membership.pk},
        ),
        {"role": "organiser"},
    )
    membership.refresh_from_db()
    assert membership.role == Role.ORGANISER
    assert not membership.tasks_limited
    assert not membership.tasks.exists()


def tasks_url(competition, membership):
    return reverse(
        "competitions:member_tasks", kwargs={"slug": competition.slug, "pk": membership.pk}
    )


def test_organiser_edits_and_lifts_a_judges_tasks(client, make_user, two_tasks, judge):
    competition, tasks = two_tasks
    organiser = make_user("org")
    Membership.objects.create(competition=competition, user=organiser, role=Role.ORGANISER)
    membership = Membership.objects.get(user=judge)
    client.force_login(organiser)
    url = tasks_url(competition, membership)
    assert client.get(url).status_code == 200
    client.post(url, {"tasks": [tasks[0].pk, tasks[1].pk]})
    assert membership.task_limit() == {tasks[0].pk, tasks[1].pk}
    client.post(url, {})
    membership.refresh_from_db()
    assert membership.task_limit() is None


def test_judge_cannot_edit_tasks(client, make_user, two_tasks, judge):
    competition, tasks = two_tasks
    other = make_user("other")
    membership = Membership.objects.create(competition=competition, user=other, role=Role.JUDGE)
    client.force_login(judge)
    assert client.post(tasks_url(competition, membership), {}).status_code == 403
    own = Membership.objects.get(user=judge)
    # Nobody changes their own membership.
    client.force_login(judge)
    assert client.post(tasks_url(competition, own), {}).status_code == 403
    assert own.task_limit() == {tasks[0].pk}


def test_tasks_page_is_for_judges_only(client, user, make_user, two_tasks):
    competition, _tasks = two_tasks
    viewer = make_user("viewer")
    membership = Membership.objects.create(competition=competition, user=viewer, role=Role.VIEWER)
    client.force_login(user)
    response = client.get(tasks_url(competition, membership))
    assert response.status_code == 302


# --- Invitations ----------------------------------------------------------------


def test_invited_judge_joins_limited(client, user, two_tasks, make_user):
    competition, tasks = two_tasks
    client.force_login(user)
    client.post(
        members_url(competition),
        {"identifier": "new@example.com", "role": "judge", "tasks": [tasks[1].pk]},
    )
    invitation = Invitation.objects.get(email="new@example.com")
    assert invitation.tasks_limited
    assert list(invitation.tasks.all()) == [tasks[1]]
    assert tasks[1].name in client.get(members_url(competition)).content.decode()
    newcomer = make_user("new")
    accept_invitation(invitation, newcomer)
    assert Membership.objects.get(user=newcomer).task_limit() == {tasks[1].pk}


def invite(competition, role, tasks=()):
    invitation, _token = Invitation.create(
        email="x@example.com",
        invited_by=None,
        competition=competition,
        role=role,
        tasks_limited=bool(tasks),
    )
    invitation.tasks.set(tasks)
    return invitation


def test_invitation_never_narrows_a_membership(two_tasks, judge, make_user):
    competition, tasks = two_tasks
    membership = Membership.objects.get(user=judge)
    # A limited invitation adds its tasks to a limited judge...
    accept_invitation(invite(competition, Role.JUDGE, [tasks[1]]), judge)
    assert membership.task_limit() == {tasks[0].pk, tasks[1].pk}
    # ...an unlimited one lifts the limit...
    accept_invitation(invite(competition, Role.JUDGE), judge)
    membership.refresh_from_db()
    assert membership.task_limit() is None
    # ...and a limited one never limits an unlimited judge.
    accept_invitation(invite(competition, Role.JUDGE, [tasks[0]]), judge)
    membership.refresh_from_db()
    assert membership.task_limit() is None


def test_limited_judge_invitation_upgrades_a_viewer(two_tasks, make_user):
    competition, tasks = two_tasks
    viewer = make_user("viewer")
    Membership.objects.create(competition=competition, user=viewer, role=Role.VIEWER)
    accept_invitation(invite(competition, Role.JUDGE, [tasks[1]]), viewer)
    membership = Membership.objects.get(user=viewer)
    assert membership.role == Role.JUDGE
    assert membership.task_limit() == {tasks[1].pk}


def test_organiser_invitation_lifts_a_limit(two_tasks, judge):
    competition, _tasks = two_tasks
    accept_invitation(invite(competition, Role.ORGANISER), judge)
    membership = Membership.objects.get(user=judge)
    assert membership.role == Role.ORGANISER
    assert not membership.tasks_limited


# --- Replacing from a backup ----------------------------------------------------


def exported(competition):
    buffer = io.BytesIO()
    export_xml(competition, buffer)
    return buffer.getvalue()


def test_replace_relinks_a_judges_tasks(two_tasks, judge):
    competition, tasks = two_tasks
    key = (tasks[0].series.name, tasks[0].name)
    report = replace_from_backup(competition, exported(competition))
    membership = Membership.objects.get(user=judge)
    (new_task,) = membership.tasks.all()
    assert (new_task.series.name, new_task.name) == key
    assert new_task.pk != tasks[0].pk
    assert membership.tasks_limited
    assert not report.warnings


def test_replace_keeps_the_limit_when_tasks_are_gone(user, two_tasks, judge):
    competition, _tasks = two_tasks
    other = import_backup(DATA / "summa.xml.gz", name="S", slug="s", owner=user).competition
    report = replace_from_backup(competition, exported(other))
    membership = Membership.objects.get(user=judge)
    assert membership.tasks_limited
    assert membership.task_limit() == set()
    assert Task.objects.filter(series__competition=competition).exists()
    assert report.warnings


def test_admin_shows_the_limit_read_only(client, make_user, two_tasks, judge):
    competition, _tasks = two_tasks
    admin = make_user("root", is_superuser=True, is_staff=True)
    client.force_login(admin)
    url = reverse("admin:competitions_competition_change", args=[competition.pk])
    assert client.get(url).status_code == 200


def test_deleting_the_tasks_of_a_code_never_widens_it(client, two_tasks):
    competition, tasks = two_tasks
    code_obj, code = AccessCode.create(competition=competition, label="Rasti 1")
    code_obj.set_tasks([tasks[0]])
    client.post(reverse("competitions:redeem_code"), {"code": code})
    tasks[0].delete()
    assert client.get(entry_url(competition, tasks[1])).status_code == 403
    assert listed_tasks(client, competition) == []


def test_created_code_is_marked_limited(client, user, two_tasks):
    competition, tasks = two_tasks
    client.force_login(user)
    url = reverse("competitions:access_codes", kwargs={"slug": competition.slug})
    client.post(url, {"label": "Rasti 2", "role": "judge", "tasks": [tasks[1].pk]})
    client.post(url, {"label": "Kaikki", "role": "judge"})
    assert AccessCode.objects.get(label="Rasti 2").tasks_limited
    assert not AccessCode.objects.get(label="Kaikki").tasks_limited


def test_limit_saved_while_a_task_is_hidden_keeps_that_task(make_user, two_tasks):
    """The form doesn't offer hidden tasks, so saving must not drop them."""
    from competitions import checkpoints
    from competitions.models import limit_tasks

    competition, tasks = two_tasks
    user = make_user("judge")
    membership = Membership.objects.create(competition=competition, user=user, role=Role.JUDGE)
    membership.set_tasks(tasks)
    checkpoints.set_hidden(tasks[1], True)
    membership.set_tasks([tasks[0]])  # what the form posts: only visible tasks
    assert set(limit_tasks(membership)) == {tasks[0], tasks[1]}
    checkpoints.set_hidden(tasks[1], False)
    assert membership.task_limit() == {tasks[0].pk, tasks[1].pk}


def test_kesk_from_a_limited_judge_drops_the_patrol_out_of_the_rest(client, two_tasks, judge):
    """By design: a patrol that drops out does not continue, so kesk entered at
    one task affects every later task, also those the judge may not enter."""
    competition, tasks = two_tasks
    first, later = sorted(tasks[:2], key=lambda t: t.number)
    Membership.objects.filter(user=judge).get().set_tasks([first])
    client.force_login(judge)
    assert post_cell(client, competition, first, "kesk").status_code == 200
    patrol = first.series.patrols.first()
    patrol.refresh_from_db()
    assert patrol.dropped_out_from == first.number
    competition.refresh_from_db()
    series = first.series
    series.competition = competition
    row = next(r for r in series_results(series).rows if r.patrol.id == patrol.pk)
    later_index = list(series.tasks.all()).index(later)
    assert row.cells[later_index] == "K"
