import io
from pathlib import Path

import pytest
from django.core.files.uploadedfile import SimpleUploadedFile
from django.db.models import Q
from django.urls import reverse

from competitions import checkpoints, trials
from competitions.backup import export_xml
from competitions.importer import ImportError_, import_backup, replace_from_backup
from competitions.models import (
    AccessCode,
    InputDefinition,
    Membership,
    Patrol,
    Role,
    Task,
    TrialExpectation,
)
from competitions.results import scoring_model
from scoring import golden

pytestmark = pytest.mark.django_db

DATA = Path(__file__).resolve().parents[2] / "scoring" / "tests" / "data" / "fixtures"
FIXTURES = sorted(
    p.name.removesuffix(".xml.gz")
    for p in DATA.glob("*.xml.gz")
    if p.name.removesuffix(".xml.gz") not in {"paska", "kisa_b"}
)


def exported(competition):
    buffer = io.BytesIO()
    export_xml(competition, buffer)
    return buffer.getvalue()


@pytest.mark.parametrize("fixture", FIXTURES)
def test_export_and_reimport_gives_the_same_results(user, fixture):
    original = import_backup(
        DATA / f"{fixture}.xml.gz", name=fixture, slug="a", owner=user
    ).competition
    copy = import_backup(exported(original), name=fixture, slug="b", owner=user).competition
    assert golden.snapshot(scoring_model(copy)) == golden.snapshot(scoring_model(original))


@pytest.fixture
def kisa_a(user):
    return import_backup(
        DATA / "kisa_a.xml.gz", name="Kisa A", slug="kisa_a", owner=user
    ).competition


def test_test_patrols_are_in_the_backup(user, kisa_a):
    task = Task.objects.filter(series__competition=kisa_a).first()
    patrol = trials.add_patrol(task.series, "Yliaika")
    definition = task.subtasks.first().inputs.first()
    patrol.values.create(definition=definition, value="5")
    TrialExpectation.objects.create(patrol=patrol, task=task, points="2.5")
    data = exported(kisa_a)
    assert b"kipina.testivartio" in data
    copy = import_backup(data, name="Copy", slug="copy", owner=user).competition
    copied = copy.series.get(name=task.series.name).trial_patrols.get()
    assert copied.name == "Yliaika"
    assert copied.values.get().value == "5"
    assert copied.expectations.get().points == "2.5"


def test_replace_keeps_members_and_relinks_codes(user, kisa_a, make_user):
    judge = make_user("judge")
    Membership.objects.create(competition=kisa_a, user=judge, role=Role.JUDGE)
    task = Task.objects.filter(series__competition=kisa_a).first()
    code, _raw = AccessCode.create(competition=kisa_a, label="Rasti 1")
    code.set_tasks([task])
    key = (task.series.name, task.name)
    backup = exported(kisa_a)
    before = golden.snapshot(scoring_model(kisa_a))

    report = replace_from_backup(kisa_a, backup)
    kisa_a.refresh_from_db()
    assert golden.snapshot(scoring_model(kisa_a)) == before
    assert Membership.objects.filter(competition=kisa_a, user=judge).exists()
    code.refresh_from_db()
    assert code.revoked_at is None
    (new_task,) = code.tasks.all()
    assert (new_task.series.name, new_task.name) == key
    assert new_task.pk != task.pk
    assert not report.warnings


def test_replace_revokes_codes_whose_tasks_are_gone(user, kisa_a):
    other = import_backup(DATA / "summa.xml.gz", name="S", slug="s", owner=user).competition
    task = Task.objects.filter(series__competition=kisa_a).first()
    code, _raw = AccessCode.create(competition=kisa_a, label="Rasti 1")
    code.set_tasks([task])
    report = replace_from_backup(kisa_a, exported(other))
    code.refresh_from_db()
    assert code.revoked_at is not None
    assert report.warnings


def test_failed_replace_changes_nothing(user, kisa_a):
    before = golden.snapshot(scoring_model(kisa_a))
    with pytest.raises(ImportError_):
        replace_from_backup(kisa_a, b"<not xml")
    assert golden.snapshot(scoring_model(kisa_a)) == before


def test_backup_and_replace_views(client, user, kisa_a, make_user):
    client.force_login(user)
    response = client.get(reverse("competitions:backup", kwargs={"slug": kisa_a.slug}))
    assert response.status_code == 200
    assert response["Content-Type"] == "application/xml"
    assert "attachment" in response["Content-Disposition"]
    url = reverse("competitions:replace", kwargs={"slug": kisa_a.slug})
    upload = SimpleUploadedFile("b.xml", response.content)
    response = client.post(url, {"file": upload})  # not confirmed
    assert response.status_code == 200
    upload = SimpleUploadedFile("b.xml", exported(kisa_a))
    response = client.post(url, {"file": upload, "confirm": "on"})
    assert response.status_code == 302

    organiser = make_user("org")
    Membership.objects.create(competition=kisa_a, user=organiser, role=Role.ORGANISER)
    client.force_login(organiser)
    assert client.get(url).status_code == 403  # replacing needs the owner
    backup = reverse("competitions:backup", kwargs={"slug": kisa_a.slug})
    assert client.get(backup).status_code == 200


def _plan(competition):
    """Checkpoints, links and hidden tasks, by name: comparable across copies."""
    result = []
    for task in Task.all_objects.filter(series__competition=competition).order_by(
        "series__position", "number", "name"
    ):
        sources = sorted(
            (i.subtask.name, i.name, i.source.subtask.name if i.source else None)
            for i in InputDefinition.objects.filter(subtask__task=task).select_related(
                "source__subtask", "subtask"
            )
        )
        result.append(
            (
                task.series.name,
                task.number,
                task.name,
                task.checkpoint.number if task.checkpoint else None,
                task.own_scoring,
                task.hidden,
                tuple(sources),
            )
        )
    templates = sorted(
        (c.number, checkpoints.signature(c.template), c.template.name)
        for c in competition.checkpoints.all()
    )
    return result, templates


def test_checkpoints_and_hidden_tasks_are_in_the_backup(user, kisa_a):
    checkpoints.from_existing_tasks(kisa_a)
    series = kisa_a.series.first()
    first, *rest = series.tasks.all()
    checkpoints.arrange(series, [("task", t.pk) for t in rest])  # hides the first
    first.refresh_from_db()
    assert first.hidden
    other = Task.objects.filter(series__competition=kisa_a).exclude(series=series).first()
    Task.all_objects.filter(pk=other.pk).update(own_scoring=True)
    extra = checkpoints.create_checkpoint(kisa_a, name="Ei vielä käytössä")
    before = _plan(kisa_a)
    data = exported(kisa_a)
    assert b"kipina.rasti" in data and b"kipina.tehtavatiedot" in data
    copy = import_backup(data, name="Copy", slug="copy", owner=user).competition
    assert _plan(copy) == before
    assert golden.snapshot(scoring_model(copy)) == golden.snapshot(scoring_model(kisa_a))
    assert copy.checkpoints.filter(number=extra.number).exists()
    # replacing from the backup replaces the checkpoints too
    report = replace_from_backup(kisa_a, data)
    assert report.competition == kisa_a
    assert _plan(kisa_a) == before


def test_import_drops_links_that_are_not_web_links(user, kisa_a):
    """Old Kipa didn't check rastikasky in its backups: a javascript: link
    would run in the visitor's browser when shown as a column heading."""
    tasks = list(Task.objects.filter(series__competition=kisa_a).order_by("pk")[:3])
    Task.objects.filter(pk=tasks[0].pk).update(instructions_url="javascript:alert(document.cookie)")
    Task.objects.filter(pk=tasks[1].pk).update(instructions_url=" JavaScript:alert(1)")
    Task.objects.filter(pk=tasks[2].pk).update(instructions_url="HTTPS://example.org/a")
    checkpoints.from_existing_tasks(kisa_a)
    template = Task.all_objects.filter(series=None, name=tasks[0].name).first()
    Task.all_objects.filter(pk=template.pk).update(instructions_url="data:text/html,x")
    copy = import_backup(exported(kisa_a), name="Copy", slug="copy", owner=user).competition
    links = set(
        Task.all_objects.filter(
            Q(series__competition=copy) | Q(checkpoint__competition=copy)
        ).values_list("instructions_url", flat=True)
    )
    assert links <= {"", "HTTPS://example.org/a"}
    assert "HTTPS://example.org/a" in links


@pytest.mark.parametrize("of_checkpoint", [False, True], ids=["series-task", "checkpoint"])
def test_instructions_form_refuses_script_links(client, user, kisa_a, of_checkpoint):
    task = Task.objects.filter(series__competition=kisa_a).first()
    if of_checkpoint:
        task = task.checkpoint.template
    client.force_login(user)
    url = reverse(
        "competitions:task_instructions", kwargs={"slug": kisa_a.slug, "task_pk": task.pk}
    )
    for link in ("JAVASCRIPT:alert(1)", "/c/other/"):
        client.post(url, {"url": link})
        task.refresh_from_db()
        assert task.instructions_url == ""


def test_control_characters_do_not_break_the_backup(user, kisa_a):
    """XML can't hold them; written as is, the backup could not be restored."""
    patrol = Patrol.objects.filter(series__competition=kisa_a).first()
    patrol.name = "Foo\x0bBar"
    patrol.save()
    copy = import_backup(exported(kisa_a), name="Copy", slug="copy", owner=user).competition
    copied = Patrol.objects.get(
        series__competition=copy, series__name=patrol.series.name, number=patrol.number
    )
    assert copied.name == "FooBar"


def test_round_trip_of_the_biggest_fixture_with_jury_decisions(user):
    """kisa_b: 32 jury decisions and a tie-break on task 20."""
    original = import_backup(
        DATA / "kisa_b.xml.gz", name="kisa_b", slug="a", owner=user
    ).competition
    copy = import_backup(exported(original), name="kisa_b", slug="b", owner=user).competition
    assert golden.snapshot(scoring_model(copy)) == golden.snapshot(scoring_model(original))


def test_replace_keeps_hidden_tasks_in_task_limits(user, kisa_a, make_user):
    from competitions.models import limit_tasks

    judge = make_user("judge")
    membership = Membership.objects.create(competition=kisa_a, user=judge, role=Role.JUDGE)
    first, second = list(Task.objects.filter(series__competition=kisa_a)[:2])
    membership.set_tasks([first, second])
    checkpoints.set_hidden(second, True)
    expected = {(t.series.name, t.name) for t in (first, second)}
    replace_from_backup(kisa_a, exported(kisa_a))
    membership.refresh_from_db()
    assert {(t.series.name, t.name) for t in limit_tasks(membership)} == expected
