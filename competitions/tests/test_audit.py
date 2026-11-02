"""The audit trail of score changes."""

import io
from pathlib import Path

import pytest
from django.contrib.auth import get_user_model
from django.core.files.uploadedfile import SimpleUploadedFile
from django.urls import reverse

from competitions.backup import export_xml
from competitions.importer import import_backup
from competitions.models import AccessCode, AuditEntry, Competition, Role

from .test_entry import post_cell

pytestmark = pytest.mark.django_db

DATA = Path(__file__).resolve().parents[2] / "scoring" / "tests" / "data" / "fixtures"


@pytest.fixture
def setup(user):
    competition = import_backup(DATA / "summa.xml.gz", name="S", slug="s", owner=user).competition
    task = competition.series.get().tasks.get()
    patrol = task.series.patrols.first()
    definition = task.subtasks.first().inputs.first()
    return competition, task, patrol, definition


def test_import_records_nothing(setup):
    assert not AuditEntry.objects.exists()


def test_entries_record_old_and_new_value_and_who(client, user, setup):
    competition, task, patrol, definition = setup
    client.force_login(user)
    row = definition.values.get(patrol=patrol)
    old, old_verification = row.value, row.verification
    post_cell(client, competition, task, patrol, definition, "7,5")
    post_cell(client, competition, task, patrol, definition, "7,5")  # unchanged: not recorded
    post_cell(client, competition, task, patrol, definition, "7", mode="verification")
    first, second = AuditEntry.objects.order_by("pk")
    assert (first.kind, first.old, first.new, first.user, first.who) == (
        "value",
        old,
        "7.5",
        user,
        user.username,
    )
    assert (first.patrol, first.task, first.competition) == (patrol, task, competition)
    assert f"{patrol.number} {patrol.name}" in first.target
    assert f"{definition.subtask.name}.{definition.name}" in first.target
    assert (second.kind, second.old, second.new) == ("verification", old_verification, "7")


def test_invalid_value_records_nothing(client, user, setup):
    competition, task, patrol, definition = setup
    client.force_login(user)
    post_cell(client, competition, task, patrol, definition, "abc")
    assert not AuditEntry.objects.exists()


def test_access_code_is_recorded(client, setup):
    competition, task, patrol, definition = setup
    code_obj, code = AccessCode.create(competition=competition, label="Rasti 3", role=Role.JUDGE)
    client.post(reverse("competitions:redeem_code"), {"code": code})
    post_cell(client, competition, task, patrol, definition, "6")
    entry = AuditEntry.objects.get()
    assert (entry.user, entry.access_code, entry.who) == (None, code_obj, "code: Rasti 3")


def test_entry_survives_deleting_the_patrol(client, user, setup):
    competition, task, patrol, definition = setup
    client.force_login(user)
    post_cell(client, competition, task, patrol, definition, "6")
    target = AuditEntry.objects.get().target
    patrol.delete()
    entry = AuditEntry.objects.get()
    assert (entry.patrol, entry.target, entry.new) == (None, target, "6")


def test_jury_and_checked_are_recorded(client, user, setup):
    competition, task, patrol, _definition = setup
    client.force_login(user)
    url = reverse(
        "competitions:save_jury",
        kwargs={"slug": competition.slug, "patrol_pk": patrol.pk, "task_pk": task.pk},
    )
    client.post(url, {"points": "5,5"})
    client.post(url, {"points": "5.5"})  # same: not recorded
    client.post(url, {"points": ""})
    client.post(
        reverse(
            "competitions:toggle_verified", kwargs={"slug": competition.slug, "task_pk": task.pk}
        )
    )
    jury_set, jury_cleared, checked = AuditEntry.objects.order_by("pk")
    assert (jury_set.kind, jury_set.old, jury_set.new) == ("jury", None, "5.5")
    assert (jury_cleared.old, jury_cleared.new) == ("5.5", None)
    assert checked.kind == "checked"
    task.refresh_from_db()
    assert (checked.old, checked.new) == (str(not task.verified), str(task.verified))


def test_replace_from_backup_is_recorded(client, user, setup):
    competition, *_ = setup
    client.force_login(user)
    stream = io.BytesIO()
    export_xml(competition, stream)
    client.post(
        reverse("competitions:replace", kwargs={"slug": competition.slug}),
        {"file": SimpleUploadedFile("backup.xml", stream.getvalue()), "confirm": "on"},
    )
    entry = AuditEntry.objects.get()
    assert (entry.kind, entry.target, entry.who) == ("replace", "backup.xml", user.username)


def test_admin_shows_the_trail_read_only(client, user, setup):
    competition, task, patrol, definition = setup
    client.force_login(user)
    post_cell(client, competition, task, patrol, definition, "6")
    admin = get_user_model().objects.create_superuser("root", password="pw-For-tests-123")
    client.force_login(admin)
    entry = AuditEntry.objects.get()
    changelist = client.get(reverse("admin:competitions_auditentry_changelist"))
    assert changelist.status_code == 200
    assert entry.target in changelist.content.decode()
    detail = client.get(reverse("admin:competitions_auditentry_change", args=[entry.pk]))
    assert detail.status_code == 200
    assert b'name="new"' not in detail.content  # no editable fields
    delete = client.post(reverse("admin:competitions_auditentry_delete", args=[entry.pk]))
    assert delete.status_code == 403
    assert AuditEntry.objects.exists()


def test_admin_can_still_delete_a_competition(client, user, setup):
    competition, task, patrol, definition = setup
    client.force_login(user)
    post_cell(client, competition, task, patrol, definition, "6")
    admin = get_user_model().objects.create_superuser("root", password="pw-For-tests-123")
    client.force_login(admin)
    url = reverse("admin:competitions_competition_delete", args=[competition.pk])
    response = client.post(url, {"post": "yes"})
    assert response.status_code == 302
    assert not Competition.objects.exists()
    assert not AuditEntry.objects.exists()
