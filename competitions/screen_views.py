"""Projector screens and the results office's progress page.

Screens are standalone pages without menus, for a projector or TV, and for
copying to a public web server (``manage.py export_screens``). They work
without JavaScript and use only relative links, so a copied directory works
anywhere.

* ``screen/<series>/`` shows one series and reloads itself every
  ``?refresh=`` seconds (default 60, 0 = never).
* ``screen/rotate/`` cycles through all series, ``?every=`` seconds each
  (default 15, like old Kipa); long lists scroll slowly while shown.
"""

from django.http import HttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.template.loader import render_to_string
from django.utils import timezone
from django.utils.http import urlencode

from .access import Perm
from .decorators import competition_view
from .progress import competition_progress
from .results import VIEWS, available_views, series_results, view_label

DEFAULT_REFRESH = 60
DEFAULT_ROTATE = 15


def _seconds(request, name, default, minimum=5, maximum=3600):
    try:
        value = int(request.GET.get(name, default))
    except ValueError:
        return default
    if value == 0:
        return 0
    return max(minimum, min(maximum, value))


def _theme(request):
    theme = request.GET.get("theme") if request is not None else None
    return theme if theme in ("light", "dark") else None


def screen_series_html(
    competition, series, *, refresh=DEFAULT_REFRESH, rotate=None, request=None, view=None
):
    """The HTML of one series' screen (also used by ``export_screens``)."""
    series.competition = competition
    view = view if view in available_views(series) else None
    result = series_results(series, view)
    context = {
        "competition": competition,
        "series": series,
        "view_label": view_label(view),
        "tasks": list(series.tasks.all()),
        "inside": [row for row in result.rows if row.group == "mukana"],
        "outside": [row for row in result.rows if row.group == "ulkona"],
        "refresh": refresh,
        "rotate": rotate,
        "updated": timezone.localtime(),
        "theme": _theme(request),
    }
    return render_to_string("competitions/screen_series.html", context, request=request)


def screen_index_html(competition, links, *, request=None):
    """The HTML of the screen index. ``links`` = [(series, relative href)]."""
    return render_to_string(
        "competitions/screen_index.html",
        {
            "competition": competition,
            "links": links,
            "live": request is not None,
            "views": [
                (v, view_label(v))
                for v in VIEWS
                if any(v in available_views(s) for s, _href in links)
            ],
            "theme": _theme(request),
        },
        request=request,
    )


@competition_view(Perm.VIEW_RESULTS)
def result_views(request, competition, access):
    """Result views: each series' results, projector screens and printing,
    also for the district championship and rovers."""
    all_series = list(competition.series.all())
    groups = [{"view": None, "label": "", "series": all_series}]
    for view in VIEWS:
        with_view = [s for s in all_series if view in available_views(s)]
        if with_view:
            groups.append({"view": view, "label": view_label(view), "series": with_view})
    return render(
        request,
        "competitions/result_views.html",
        {"competition": competition, "access": access, "groups": groups},
    )


@competition_view(Perm.VIEW_RESULTS)
def screen_index(request, competition, access):
    links = [(s, f"{s.pk}/") for s in competition.series.all()]
    return HttpResponse(screen_index_html(competition, links, request=request))


@competition_view(Perm.VIEW_RESULTS)
def screen_rotate(request, competition, access):
    first = competition.series.first()
    if first is None:
        return redirect("competitions:screen_index", slug=competition.slug)
    every = _seconds(request, "every", DEFAULT_ROTATE) or DEFAULT_ROTATE
    query = {k: v for k, v in request.GET.items() if k != "every"}
    url = f"../{first.pk}/?{urlencode({**query, 'rotate': every})}"
    return redirect(url)


@competition_view(Perm.VIEW_RESULTS)
def screen_series(request, competition, access, series_pk):
    all_series = list(competition.series.all())
    series = get_object_or_404(competition.series, pk=series_pk)
    rotate = None
    if "rotate" in request.GET:
        seconds = _seconds(request, "rotate", DEFAULT_ROTATE) or DEFAULT_ROTATE
        index = all_series.index(series)
        following = all_series[(index + 1) % len(all_series)]
        query = urlencode({**request.GET.dict(), "rotate": seconds})
        rotate = {"seconds": seconds, "href": f"../{following.pk}/?{query}"}
    refresh = _seconds(request, "refresh", DEFAULT_REFRESH)
    if request.GET.get("print") == "1":  # opened for printing: stay put
        refresh, rotate = 0, None
    html = screen_series_html(
        competition,
        series,
        refresh=refresh,
        rotate=rotate,
        request=request,
        view=request.GET.get("view"),
    )
    return HttpResponse(html)


@competition_view(Perm.VIEW_RESULTS)
def screen_all(request, competition, access):
    """All series on one page, one per printed page."""
    sections = []
    for series in competition.series.all():
        series.competition = competition
        view = request.GET.get("view")
        view = view if view in available_views(series) else None
        if request.GET.get("view") and view is None:
            continue  # a view of the competition: series without it are left out
        result = series_results(series, view)
        sections.append(
            {
                "series": series,
                "view_label": view_label(view),
                "tasks": list(series.tasks.all()),
                "inside": [row for row in result.rows if row.group == "mukana"],
                "outside": [row for row in result.rows if row.group == "ulkona"],
            }
        )
    return render(
        request,
        "competitions/screen_all.html",
        {
            "competition": competition,
            "sections": sections,
            "updated": timezone.localtime(),
            "theme": _theme(request),
        },
    )


@competition_view(Perm.ENTER_RESULTS)
def progress(request, competition, access):
    series_progress = competition_progress(competition, with_errors=True)
    numbers = sorted({t.task.number for s in series_progress for t in s.tasks})
    rows = []
    for number in numbers:
        cells = []
        for s in series_progress:
            cells.append([t for t in s.tasks if t.task.number == number])
        rows.append({"number": number, "cells": cells})
    enterable = {
        t.task.pk for s in series_progress for t in s.tasks if access.can_enter_task(t.task)
    }
    template = "competitions/progress.html"
    if request.headers.get("HX-Request"):
        template = "competitions/_progress_table.html"
    return render(
        request,
        template,
        {
            "competition": competition,
            "access": access,
            "series_progress": series_progress,
            "rows": rows,
            "enterable": enterable,
            "updated": timezone.localtime(),
        },
    )
