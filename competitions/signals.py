"""Mark a competition's cached results stale whenever its data changes.

The bump also keeps double-entry tasks' checked flags up to date
(``checking.resync``), limited to the changed object's series.

Saves of any competition data bump the version. Deletes are handled for
the structural models only: input values are deleted in bulk by cascades,
and connecting a delete signal to them would make Django load every row
before deleting. Code that deletes input values directly must call
``bump_data_version`` itself.
"""

from django.db.models.signals import m2m_changed, post_delete, post_save

from .cache import bump_data_version
from .models import (
    Competition,
    InputDefinition,
    InputValue,
    JuryOverride,
    Parameter,
    Patrol,
    Ranking,
    Selection,
    Series,
    SubTask,
    Task,
)


def _task_competition(task):
    if task.series_id is None:  # a checkpoint's template: not in any results
        return None
    return task.series.competition


def competition_of(instance):
    if isinstance(instance, Series):
        return instance.competition
    if isinstance(instance, Patrol):
        return instance.series.competition
    if isinstance(instance, Task):
        return _task_competition(instance)
    if isinstance(instance, SubTask):
        return _task_competition(instance.task)
    if isinstance(instance, Parameter | InputDefinition):
        return _task_competition(instance.subtask.task)
    if isinstance(instance, Ranking | Selection):
        return instance.competition
    if isinstance(instance, InputValue | JuryOverride):
        return instance.patrol.series.competition
    return None


def series_of(instance):
    """The series whose results the change affects, if it is one series."""
    if isinstance(instance, Patrol | Task):
        return instance.series
    if isinstance(instance, SubTask):
        return instance.task.series
    if isinstance(instance, Parameter | InputDefinition):
        return instance.subtask.task.series
    if isinstance(instance, InputValue | JuryOverride):
        return instance.patrol.series
    return None


def data_changed(sender, instance, raw=False, origin=None, **kwargs):
    if raw or isinstance(origin, Competition):
        return  # fixture loading, or the whole competition is being deleted
    try:
        competition = competition_of(instance)
        if competition is not None and competition.pk:
            bump_data_version(competition, series_of(instance))
    except Exception:  # noqa: BLE001, S110 - parent already gone in a cascade
        pass


def membership_changed(sender, instance, action, **kwargs):
    """A ranking's or selection's patrols changed (either side of the relation)."""
    if action.startswith("post_"):
        data_changed(sender, instance)


_SAVED = (Series, Patrol, Task, SubTask, Parameter, InputDefinition, InputValue, JuryOverride)
for model in (*_SAVED, Ranking, Selection):
    post_save.connect(data_changed, sender=model, dispatch_uid=f"kipina-data-{model.__name__}")
for model in (
    Series,
    Patrol,
    Task,
    SubTask,
    Parameter,
    InputDefinition,
    JuryOverride,
    Ranking,
    Selection,
):
    post_delete.connect(data_changed, sender=model, dispatch_uid=f"kipina-del-{model.__name__}")
for model in (Ranking, Selection):
    m2m_changed.connect(
        membership_changed,
        sender=model.patrols.through,
        dispatch_uid=f"kipina-m2m-{model.__name__}",
    )
