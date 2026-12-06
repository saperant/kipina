import json
import sqlite3
from datetime import timedelta

import pytest
from django.contrib.sessions.models import Session
from django.core.cache import cache
from django.core.management import call_command
from django.db import connection
from django.urls import reverse
from django.utils import timezone

from accounts.models import Invitation
from maintenance import backup

pytestmark = pytest.mark.django_db


@pytest.fixture(autouse=True)
def data_dir(settings, tmp_path):
    settings.DATA_DIR = tmp_path
    return tmp_path


@pytest.fixture
def admin_client(client, make_user):
    client.force_login(make_user("root", is_staff=True, is_superuser=True, email="root@x.fi"))
    return client


def test_maintenance_is_for_superusers_only(client, make_user):
    client.force_login(make_user("staff", is_staff=True))
    assert client.get(reverse("admin:maintenance")).status_code == 404
    client.logout()
    assert client.get(reverse("admin:maintenance")).status_code == 302


def test_maintenance_page_shows_status(admin_client):
    response = admin_client.get(reverse("admin:maintenance"))
    assert response.status_code == 200
    status = response.context["status"]
    assert status["database"]["vendor"] == connection.vendor
    assert status["database"]["size"] is not None
    assert status["database"]["unapplied_migrations"] == []
    assert status["counts"]["users"] == 1


def test_admin_index_links_to_maintenance(admin_client):
    assert reverse("admin:maintenance") in admin_client.get(reverse("admin:index")).content.decode()


# SQLite backup/checkpoint need the data committed, as in real requests.
@pytest.mark.django_db(transaction=True)
def test_backup_create_download_delete(admin_client, data_dir, competition):
    admin_client.post(reverse("admin:maintenance_backup"))
    [path] = backup.list_backups()
    assert path.parent == data_dir / "backups"
    if connection.vendor == "sqlite":
        with sqlite3.connect(path) as db:
            rows = db.execute("SELECT slug FROM competitions_competition").fetchall()
        assert rows == [("kide25",)]
    else:
        dump = json.loads(path.read_text())
        assert {"model": "competitions.competition", "slug": "kide25"} in [
            {"model": o["model"], "slug": o["fields"].get("slug")} for o in dump
        ]

    response = admin_client.get(reverse("admin:maintenance_backup_download", args=[path.name]))
    assert response.status_code == 200
    assert response.headers["Content-Disposition"].startswith("attachment")

    admin_client.post(reverse("admin:maintenance_backup_delete", args=[path.name]))
    assert backup.list_backups() == []


@pytest.mark.parametrize("name", ["..%2Fsecret_key", "secret_key", "kipina-1.sqlite3"])
def test_backup_download_rejects_other_files(admin_client, data_dir, name):
    (data_dir / "secret_key").write_text("x")
    assert admin_client.get(f"/admin/maintenance/backup/{name}/").status_code == 404


@pytest.mark.django_db(transaction=True)
def test_backup_command_prunes(data_dir):
    for stamp in ["20260101-000000", "20260102-000000", "20260103-000000"]:
        (backup.backup_dir() / f"kipina-{stamp}.sqlite3").write_text("")
    call_command("backup", keep=2)
    names = [p.name for p in backup.list_backups()]
    assert len(names) == 2
    assert "kipina-20260101-000000.sqlite3" not in names


def test_cleanup_removes_expired_sessions_and_old_invitations(admin_client):
    Session.objects.create(session_key="old", session_data="", expire_date=timezone.now())
    old, _ = Invitation.create(email="old@x.fi", invited_by=None)
    Invitation.objects.filter(pk=old.pk).update(expires_at=timezone.now() - timedelta(days=100))
    Invitation.create(email="new@x.fi", invited_by=None)
    admin_client.post(reverse("admin:maintenance_action", args=["cleanup"]))
    assert not Session.objects.filter(session_key="old").exists()
    assert list(Invitation.objects.values_list("email", flat=True)) == ["new@x.fi"]


def test_clear_cache(admin_client):
    cache.set("x", 1)
    admin_client.post(reverse("admin:maintenance_action", args=["clear-cache"]))
    assert cache.get("x") is None


def test_test_email(admin_client, mailoutbox):
    admin_client.post(reverse("admin:maintenance_action", args=["test-email"]))
    assert mailoutbox[0].to == ["root@x.fi"]


# SQLite backup/checkpoint need the data committed, as in real requests.
@pytest.mark.django_db(transaction=True)
def test_optimize_db(admin_client):
    response = admin_client.post(reverse("admin:maintenance_action", args=["optimize-db"]))
    assert response.status_code == 302


def test_unknown_action_and_get_are_rejected(admin_client):
    assert admin_client.post(reverse("admin:maintenance_action", args=["nope"])).status_code == 404
    assert (
        admin_client.get(reverse("admin:maintenance_action", args=["cleanup"])).status_code == 405
    )


@pytest.mark.skipif(connection.vendor != "sqlite", reason="SQLite only")
def test_backup_refuses_to_run_inside_transaction():
    with pytest.raises(RuntimeError):
        backup.create_backup()


def test_version_comes_from_pyproject_when_not_installed(tmp_path, settings, monkeypatch):
    from importlib.metadata import PackageNotFoundError

    from maintenance import status

    def not_installed(name):
        raise PackageNotFoundError(name)

    monkeypatch.setattr(status, "version", not_installed)
    (tmp_path / "pyproject.toml").write_text('[project]\nname = "kipina"\nversion = "1.2.3"\n')
    settings.BASE_DIR = tmp_path
    assert status.kipina_version() == "1.2.3"
    (tmp_path / "pyproject.toml").unlink()
    assert status.kipina_version() == "dev"
