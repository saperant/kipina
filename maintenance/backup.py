"""Database backups into ``DATA_DIR/backups``.

SQLite databases are copied with SQLite's online backup API, which gives a
consistent snapshot while Kipinä keeps running. Other databases are dumped as
Django JSON fixtures (restorable with ``manage.py loaddata``); for PostgreSQL
in production, ``pg_dump`` remains the primary backup tool.
"""

import re
import sqlite3
from pathlib import Path

from django.conf import settings
from django.core.management import call_command
from django.db import connection
from django.utils import timezone

BACKUP_NAME = re.compile(r"^kipina-\d{8}-\d{6}\.(sqlite3|json)$")


def backup_dir() -> Path:
    path = Path(settings.DATA_DIR) / "backups"
    path.mkdir(parents=True, exist_ok=True)
    return path


def is_sqlite():
    return connection.vendor == "sqlite"


def create_backup() -> Path:
    stamp = timezone.localtime().strftime("%Y%m%d-%H%M%S")
    if is_sqlite():
        target = backup_dir() / f"kipina-{stamp}.sqlite3"
        if connection.in_atomic_block:
            # sqlite3's backup() would wait forever for our own open transaction.
            raise RuntimeError("SQLite backup cannot run inside a transaction")
        connection.ensure_connection()
        destination = sqlite3.connect(target)
        try:
            connection.connection.backup(destination)
        finally:
            destination.close()
    else:
        target = backup_dir() / f"kipina-{stamp}.json"
        call_command(
            "dumpdata",
            natural_foreign=True,
            use_base_manager=True,  # hidden tasks, patrols that did not arrive
            exclude=["contenttypes", "auth.permission", "sessions", "admin.logentry"],
            indent=1,
            output=str(target),
            verbosity=0,
        )
    return target


def list_backups():
    files = [p for p in backup_dir().iterdir() if BACKUP_NAME.match(p.name)]
    return sorted(files, key=lambda p: p.name, reverse=True)


def get_backup(name) -> Path | None:
    """Return the backup file called ``name``, or None. Never leaves the backup dir."""
    if not BACKUP_NAME.match(name):
        return None
    path = backup_dir() / name
    return path if path.is_file() else None


def prune_backups(keep):
    removed = []
    for path in list_backups()[keep:]:
        path.unlink()
        removed.append(path)
    return removed
