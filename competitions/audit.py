"""Audit trail of score changes (``AuditEntry``), shown in the admin.

Views call these helpers after a successful change, inside the same
transaction, so an entry exists exactly when the change was saved.
"""

from django.utils.translation import gettext as _

from .models import AuditEntry


def _who(request, access):
    if request is not None and request.user.is_authenticated:
        return {"user": request.user, "who": request.user.get_username()}
    code = access.access_codes[0] if access is not None and access.access_codes else None
    if code is not None:
        return {"access_code": code, "who": f"code: {code.label}"}
    return {"who": ""}


def _task_text(task):
    return f"{task.series.name} / {task.number}. {task.name}"


def _patrol_text(patrol):
    return f"{patrol.number} {patrol.name}"


def record_input(request, access, patrol, definition, kind, old, new):
    task = definition.subtask.task
    return AuditEntry.objects.create(
        competition_id=task.series.competition_id,
        kind=kind,
        patrol=patrol,
        task=task,
        target=f"{_task_text(task)} / {_patrol_text(patrol)} / "
        f"{definition.subtask.name}.{definition.name}",
        old=old,
        new=new,
        **_who(request, access),
    )


def record_jury(request, access, patrol, task, old, new):
    return AuditEntry.objects.create(
        competition_id=task.series.competition_id,
        kind=AuditEntry.Kind.JURY,
        patrol=patrol,
        task=task,
        target=f"{_task_text(task)} / {_patrol_text(patrol)}",
        old=old,
        new=new,
        **_who(request, access),
    )


def record_checked(request, access, task):
    return AuditEntry.objects.create(
        competition_id=task.series.competition_id,
        kind=AuditEntry.Kind.CHECKED,
        task=task,
        target=_task_text(task),
        old=str(not task.verified),
        new=str(task.verified),
        **_who(request, access),
    )


def record_auto_checked(task):
    """Double entry: the task became checked (or not) because of its entries."""
    return AuditEntry.objects.create(
        competition_id=task.series.competition_id,
        kind=AuditEntry.Kind.CHECKED,
        task=task,
        target=_task_text(task),
        old=str(not task.verified),
        new=str(task.verified),
        who=_("automatic: double entry"),
    )


def record_move(request, access, patrol, old_series, new_series, moved, lost):
    """``old``/``new`` are the series; ``target`` tells what happened to the results."""
    return AuditEntry.objects.create(
        competition_id=new_series.competition_id,
        kind=AuditEntry.Kind.MOVE,
        patrol=patrol,
        target=_("%(patrol)s: %(moved)s results moved, %(lost)s deleted")
        % {"patrol": _patrol_text(patrol), "moved": moved, "lost": lost},
        old=old_series.name,
        new=new_series.name,
        **_who(request, access),
    )


def record_rules(request, access, competition, old):
    """The competition's scoring rules changed (every result may change)."""
    return AuditEntry.objects.create(
        competition=competition,
        kind=AuditEntry.Kind.RULES,
        target=competition.name,
        old=old,
        new=competition.scoring_rules,
        **_who(request, access),
    )


def record_replace(request, access, competition, filename):
    return AuditEntry.objects.create(
        competition=competition,
        kind=AuditEntry.Kind.REPLACE,
        target=filename or "",
        **_who(request, access),
    )
