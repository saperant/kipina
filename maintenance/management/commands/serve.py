import os

from django.conf import settings
from django.core.management import call_command
from django.core.management.base import BaseCommand


class Command(BaseCommand):
    help = (
        "Run Kipinä for real use without a container (e.g. on a laptop at the "
        "competition site): migrate, collect static files and serve with waitress."
    )

    def add_arguments(self, parser):
        parser.add_argument("--host", default=os.environ.get("KIPINA_HOST", "0.0.0.0"))  # noqa: S104
        parser.add_argument("--port", type=int, default=int(os.environ.get("KIPINA_PORT", "8000")))
        parser.add_argument("--threads", type=int, default=8)
        parser.add_argument("--no-migrate", action="store_true")

    def handle(self, *args, host, port, threads, no_migrate, **options):
        from waitress import serve

        if not no_migrate:
            call_command("migrate", interactive=False, verbosity=1)
        call_command("collectstatic", interactive=False, verbosity=0)
        # Import only now: WhiteNoise indexes the static files when loaded.
        from config.wsgi import application

        if settings.DEBUG:
            self.stderr.write(self.style.WARNING("DEBUG is on. Set KIPINA_ENV=production."))
        self.stdout.write(self.style.SUCCESS(f"Kipinä is running at http://{host}:{port}/"))
        serve(application, host=host, port=port, threads=threads, ident="Kipinä")
