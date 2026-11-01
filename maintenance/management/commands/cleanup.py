from django.core.management.base import BaseCommand

from maintenance.cleanup import cleanup


class Command(BaseCommand):
    help = "Remove expired sessions and old invitations. Safe to run e.g. daily from cron."

    def handle(self, *args, **options):
        result = cleanup()
        self.stdout.write(
            self.style.SUCCESS(
                f"Removed {result['sessions']} expired sessions "
                f"and {result['invitations']} old invitations."
            )
        )
