from django.core.management.base import BaseCommand

from maintenance.backup import create_backup, prune_backups


class Command(BaseCommand):
    help = "Back up the database into DATA_DIR/backups (safe while Kipinä is running)."

    def add_arguments(self, parser):
        parser.add_argument(
            "--keep", type=int, default=None, help="Delete all but the newest N backups."
        )

    def handle(self, *args, keep=None, **options):
        path = create_backup()
        self.stdout.write(self.style.SUCCESS(f"Backup written: {path}"))
        if keep is not None:
            for removed in prune_backups(keep):
                self.stdout.write(f"Removed old backup: {removed.name}")
