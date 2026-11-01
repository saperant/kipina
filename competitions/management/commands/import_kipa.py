from pathlib import Path

from django.contrib.auth import get_user_model
from django.core.management.base import BaseCommand, CommandError
from django.utils.text import slugify

from competitions.importer import ImportError_, import_backup


class Command(BaseCommand):
    help = "Import a competition from a legacy Kipa XML backup."

    def add_arguments(self, parser):
        parser.add_argument("file", type=Path)
        parser.add_argument("--name", help="Competition name (default: from the file name)")
        parser.add_argument("--slug", help="Short name for URLs (default: from the name)")
        parser.add_argument("--owner", help="Username of the owner")
        parser.add_argument("--public", action="store_true", help="Make results public")

    def handle(self, *args, file, name=None, slug=None, owner=None, public=False, **options):
        if not file.exists():
            raise CommandError(f"{file} not found")
        name = name or file.name.split(".")[0].replace("_", " ")
        slug = slug or slugify(name)
        user = None
        if owner:
            try:
                user = get_user_model().objects.get(username=owner)
            except get_user_model().DoesNotExist:
                raise CommandError(f"No user {owner!r}") from None
        try:
            report = import_backup(file, name=name, slug=slug, owner=user, results_public=public)
        except ImportError_ as exc:
            raise CommandError("\n".join([str(exc), *exc.problems])) from exc
        counts = ", ".join(f"{v} {k}" for k, v in report.counts.items())
        self.stdout.write(self.style.SUCCESS(f"Imported {report.competition.slug}: {counts}"))
        for warning in report.warnings:
            self.stdout.write(self.style.WARNING(f"  {warning}"))
