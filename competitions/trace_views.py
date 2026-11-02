"""The calculation trace page of a task (old Kipa's "laskennan vaiheet")."""

from django.shortcuts import get_object_or_404, render
from django.utils.translation import gettext as _

from scoring.trace import trace

from . import trials
from .access import Perm
from .decorators import competition_view
from .models import Task
from .results import scoring_model


@competition_view(Perm.EDIT_SETUP)
def task_trace(request, competition, access, task_pk):
    task = get_object_or_404(Task, pk=task_pk, series__competition=competition)
    series = task.series
    series.competition = competition
    patrols = list(series.patrols.all())
    test_patrols = list(series.trial_patrols.all())

    choice = request.GET.get("patrol", "")
    kind, _sep, pk = choice.partition("-")
    if not pk.isdigit():
        kind, pk = ("p", str(patrols[0].pk)) if patrols else ("t", "")
        if not patrols and test_patrols:
            pk = str(test_patrols[0].pk)
    model = trials.trial_model(series) if kind == "t" else scoring_model(competition, [series])
    model_series = model.series[0]
    model_task = next(t for t in model_series.tasks if t.id == task.pk)
    model_patrol = next((p for p in model_series.patrols if pk.isdigit() and p.id == int(pk)), None)
    result = trace(model, model_series, model_task, model_patrol) if model_patrol else None
    return render(
        request,
        "competitions/task_trace.html",
        {
            "competition": competition,
            "access": access,
            "task": task,
            "series": series,
            "options": [
                (_("Patrols"), [(f"p-{p.pk}", f"{p.number} {p.name}") for p in patrols]),
                (_("Test patrols"), [(f"t-{p.pk}", p.name) for p in test_patrols]),
            ],
            "selected": f"{kind}-{pk}" if model_patrol else "",
            "patrol": model_patrol,
            "trace": result,
        },
    )
