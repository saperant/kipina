"""Editing a competition's series and patrols."""

from django.contrib import messages
from django.db import transaction
from django.db.models import Max
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils.translation import gettext as _

from . import patrols
from .access import Perm
from .decorators import competition_view
from .forms import PatrolForm, SeriesForm
from .models import Patrol, Series


def _series(competition, pk):
    return get_object_or_404(Series, pk=pk, competition=competition)


@competition_view(Perm.EDIT_SETUP)
def series_create(request, competition, access):
    form = SeriesForm(request.POST or None)
    if form.is_valid():
        series = form.save(commit=False)
        series.competition = competition
        series.position = (competition.series.aggregate(m=Max("position"))["m"] or 0) + 1
        series.save()
        messages.success(request, _("Series %(name)s created.") % {"name": series.name})
        return redirect("competitions:series_patrols", slug=competition.slug, series_pk=series.pk)
    return render(
        request,
        "competitions/setup_form.html",
        {"competition": competition, "access": access, "form": form, "title": _("New series")},
    )


@competition_view(Perm.EDIT_SETUP)
def series_edit(request, competition, access, series_pk):
    series = _series(competition, series_pk)
    form = SeriesForm(request.POST or None, instance=series)
    if form.is_valid():
        form.save()
        messages.success(request, _("Series saved."))
        return redirect("competitions:series_results", slug=competition.slug, series_pk=series.pk)
    return render(
        request,
        "competitions/setup_form.html",
        {
            "competition": competition,
            "access": access,
            "form": form,
            "title": _("Series %(name)s") % {"name": series.name},
            "delete_link": reverse(
                "competitions:series_delete",
                kwargs={"slug": competition.slug, "series_pk": series.pk},
            ),
        },
    )


@competition_view(Perm.EDIT_SETUP)
def series_delete(request, competition, access, series_pk):
    series = _series(competition, series_pk)
    if request.method == "POST":
        name = series.name
        series.delete()
        messages.success(request, _("Series %(name)s deleted.") % {"name": name})
        return redirect(competition)
    return render(
        request,
        "competitions/setup_delete.html",
        {
            "competition": competition,
            "access": access,
            "object": series,
            "warning": _(
                "This deletes the series %(name)s with its %(patrols)s patrols, %(tasks)s tasks "
                "and all their results."
            )
            % {
                "name": series.name,
                "patrols": Patrol.all_objects.filter(series=series).count(),
                "tasks": series.tasks.count(),
            },
        },
    )


@competition_view(Perm.EDIT_SETUP)
def patrol_create(request, competition, access, series_pk):
    series = _series(competition, series_pk)
    next_number = (
        Patrol.all_objects.filter(series=series).aggregate(m=Max("number"))["m"] or 0
    ) + 1
    form = PatrolForm(request.POST or None, series=series, initial={"number": next_number})
    if form.is_valid():
        patrol = form.save(commit=False)
        patrol.series = series
        patrol.save()
        messages.success(request, _("Patrol %(patrol)s added.") % {"patrol": patrol})
        if "add_another" in request.POST:
            return redirect(
                "competitions:patrol_create", slug=competition.slug, series_pk=series.pk
            )
        return redirect("competitions:series_patrols", slug=competition.slug, series_pk=series.pk)
    return render(
        request,
        "competitions/setup_form.html",
        {
            "competition": competition,
            "access": access,
            "form": form,
            "title": _("New patrol in %(series)s") % {"series": series.name},
            "add_another": True,
        },
    )


@competition_view(Perm.EDIT_SETUP)
def patrol_edit(request, competition, access, patrol_pk):
    patrol = get_object_or_404(Patrol.all_objects, pk=patrol_pk, series__competition=competition)
    old_series = patrol.series
    form = PatrolForm(request.POST or None, instance=patrol, series=old_series)
    if form.is_valid():
        target = form.target_series()
        if target != old_series:
            patrol.series = old_series  # the form may have set it; plan from the old one
            plan = patrols.plan_move(patrol, target)
            if plan.lost and not form.cleaned_data.get("confirm_move"):
                form.ask_to_confirm_move(plan.lost)
            else:
                with transaction.atomic():
                    patrol = form.save(commit=False)
                    patrol.series = old_series
                    patrols.move(plan, request, access)
                for name in plan.unmapped:
                    messages.warning(
                        request,
                        _("Check “%(field)s”: series %(series)s has no task matching it.")
                        % {"field": Patrol._meta.get_field(name).verbose_name, "series": target},
                    )
                messages.success(
                    request,
                    _("Patrol %(patrol)s moved to series %(series)s.")
                    % {"patrol": patrol, "series": target},
                )
                return redirect(
                    "competitions:series_patrols", slug=competition.slug, series_pk=target.pk
                )
    if form.is_valid():
        form.save()
        messages.success(request, _("Patrol %(patrol)s saved.") % {"patrol": patrol})
        return redirect(
            "competitions:series_patrols", slug=competition.slug, series_pk=patrol.series_id
        )
    return render(
        request,
        "competitions/setup_form.html",
        {
            "competition": competition,
            "access": access,
            "form": form,
            "title": _("Patrol %(patrol)s") % {"patrol": patrol},
            "delete_link": reverse(
                "competitions:patrol_delete",
                kwargs={"slug": competition.slug, "patrol_pk": patrol.pk},
            ),
        },
    )


@competition_view(Perm.EDIT_SETUP)
def patrol_delete(request, competition, access, patrol_pk):
    patrol = get_object_or_404(Patrol.all_objects, pk=patrol_pk, series__competition=competition)
    if request.method == "POST":
        series_pk = patrol.series_id
        patrol.delete()
        messages.success(request, _("Patrol %(patrol)s deleted.") % {"patrol": patrol})
        return redirect("competitions:series_patrols", slug=competition.slug, series_pk=series_pk)
    return render(
        request,
        "competitions/setup_delete.html",
        {
            "competition": competition,
            "access": access,
            "object": patrol,
            "warning": _("This deletes patrol %(patrol)s and the %(count)s results entered for it.")
            % {"patrol": patrol, "count": patrol.input_values.count()},
        },
    )
