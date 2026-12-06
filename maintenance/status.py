"""System status shown on the admin maintenance page."""

import platform
import tomllib
from importlib.metadata import PackageNotFoundError, version
from pathlib import Path

import django
from django.conf import settings
from django.contrib.auth import get_user_model
from django.contrib.sessions.models import Session
from django.db import DEFAULT_DB_ALIAS, connection, connections
from django.db.migrations.executor import MigrationExecutor
from django.utils import timezone

from accounts.models import Invitation
from competitions.models import AccessCode, Competition


def kipina_version():
    """The installed package's version, else the one in ``pyproject.toml``
    (Kipinä runs from a source checkout and is not installed as a package)."""
    try:
        return version("kipina")
    except PackageNotFoundError:
        pass
    try:
        with open(Path(settings.BASE_DIR) / "pyproject.toml", "rb") as file:
            return tomllib.load(file)["project"]["version"]
    except (OSError, KeyError, tomllib.TOMLDecodeError):
        return "dev"


def database_size():
    if connection.vendor == "sqlite":
        path = Path(connection.settings_dict["NAME"])
        files = [path, path.with_name(path.name + "-wal")]
        return sum(f.stat().st_size for f in files if f.exists())
    if connection.vendor == "postgresql":
        with connection.cursor() as cursor:
            cursor.execute("SELECT pg_database_size(current_database())")
            return cursor.fetchone()[0]
    return None


def unapplied_migrations():
    executor = MigrationExecutor(connections[DEFAULT_DB_ALIAS])
    plan = executor.migration_plan(executor.loader.graph.leaf_nodes())
    return [f"{migration.app_label}.{migration.name}" for migration, _ in plan]


def system_status():
    now = timezone.now()
    db = connection.settings_dict
    return {
        "versions": {
            "Kipinä": kipina_version(),
            "Django": django.get_version(),
            "Python": platform.python_version(),
        },
        "database": {
            "vendor": connection.vendor,
            "name": str(db["NAME"]),
            "size": database_size(),
            "unapplied_migrations": unapplied_migrations(),
        },
        "config": {
            "environment": settings.ENVIRONMENT,
            "debug": settings.DEBUG,
            "signup_mode": settings.SIGNUP_MODE,
            "email_enabled": settings.EMAIL_ENABLED,
            "email_backend": settings.EMAIL_BACKEND.rsplit(".", 2)[-2],
            "cache": settings.CACHES["default"]["BACKEND"].rsplit(".", 1)[-1],
            "data_dir": str(settings.DATA_DIR),
            "language": settings.LANGUAGE_CODE,
            "time_zone": settings.TIME_ZONE,
        },
        "counts": {
            "users": get_user_model().objects.filter(is_active=True).count(),
            "competitions": Competition.objects.count(),
            "access_codes": AccessCode.objects.usable().count(),
            "pending_invitations": Invitation.objects.pending().count(),
            "active_sessions": Session.objects.filter(expire_date__gt=now).count(),
        },
    }
