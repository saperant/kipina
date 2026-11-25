"""Write a competition's result screens as static HTML, e.g. for a public web
server that spectators reach with a QR code.

    manage.py export_screens kide-25 /srv/www/kide25
    manage.py export_screens kide-25 out --every 60 --after "rsync -a out/ www:/var/www/kide25/"

Writes ``index.html`` (links to the series) and ``<series>/index.html`` per
series, and ``<ranking or selection>/<series>/index.html`` for each ranking
and selection in the series that have patrols in it. The pages are
self-contained (no external files) and reload themselves every ``--refresh``
seconds in the browser.
"""

import shlex
import subprocess
import time
from pathlib import Path

from django.core.management.base import BaseCommand, CommandError
from django.utils import translation
from django.utils.text import slugify

from competitions.models import Competition
from competitions.results import competition_views
from competitions.screen_views import DEFAULT_REFRESH, screen_index_html, screen_series_html


def _directory_names(items, used=None):
    """{key: unique directory name} for ``items`` = [(key, name)]."""
    names, used = {}, set() if used is None else used
    for key, text in items:
        name = slugify(text) or str(key)
        if name in used:
            name = f"{name}-{key}"
        used.add(name)
        names[key] = name
    return names


def export(competition, target: Path, *, refresh=DEFAULT_REFRESH):
    """Write the screens; returns the written files."""
    series_list = list(competition.series.all())
    used = set()
    names = _directory_names([(s.pk, s.name) for s in series_list], used)
    views = competition_views(competition)
    # Apart from the series' directories, so that a ranking named like a series
    # doesn't overwrite it.
    view_names = _directory_names([(v.key, v.label) for v in views], used)
    written = []

    def write(path, html):
        path.parent.mkdir(parents=True, exist_ok=True)
        temporary = path.with_suffix(".tmp")
        temporary.write_text(html, encoding="utf-8")
        temporary.replace(path)  # atomic: visitors never see half a file
        written.append(path)

    links = [(s, f"{names[s.pk]}/") for s in series_list]
    view_links = [
        (v, [(s, f"{view_names[v.key]}/{names[s.pk]}/") for s in series_list if s.pk in v.series])
        for v in views
    ]
    write(target / "index.html", screen_index_html(competition, links, view_links=view_links))
    for series in series_list:
        html = screen_series_html(competition, series, refresh=refresh)
        write(target / names[series.pk] / "index.html", html)
    for view in views:
        for series in series_list:
            if series.pk in view.series:
                html = screen_series_html(competition, series, refresh=refresh, view=view.key)
                write(target / view_names[view.key] / names[series.pk] / "index.html", html)
    return written


class Command(BaseCommand):
    help = "Write a competition's result screens as static HTML files."

    def add_arguments(self, parser):
        parser.add_argument("competition", help="Short name (slug) of the competition")
        parser.add_argument("directory", type=Path)
        parser.add_argument(
            "--refresh",
            type=int,
            default=DEFAULT_REFRESH,
            help="Seconds between reloads in the browser (0 = never)",
        )
        parser.add_argument(
            "--every", type=int, help="Keep exporting every N seconds until interrupted"
        )
        parser.add_argument(
            "--after", help="Command to run after each export, e.g. rsync to a web server"
        )
        parser.add_argument("--language", help="Language of the pages (default: site default)")

    def handle(self, *args, competition, directory, refresh, every, after, language, **options):
        try:
            competition = Competition.objects.get(slug=competition)
        except Competition.DoesNotExist:
            raise CommandError(f"No competition {competition!r}") from None
        if every is not None and every < 5:
            raise CommandError("--every must be at least 5 seconds")
        from django.conf import settings

        with translation.override(language or settings.LANGUAGE_CODE):
            while True:
                competition.refresh_from_db()
                written = export(competition, directory, refresh=refresh)
                self.stdout.write(f"Wrote {len(written)} files to {directory}")
                if after:
                    result = subprocess.run(shlex.split(after), check=False)  # noqa: S603
                    if result.returncode:
                        self.stderr.write(f"--after command failed ({result.returncode})")
                if every is None:
                    break
                time.sleep(every)
