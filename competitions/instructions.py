"""Task instructions (tehtäväkäsky): a web link or an uploaded PDF.

A checkpoint's template has the instructions of every series visiting it. A
series task may override them with its own link or PDF; with neither, the
checkpoint's are used. A task's own PDF wins over its own link.
"""

from django.db import transaction
from django.urls import reverse
from django.utils.translation import gettext as _

from . import entry
from .cache import bump_data_version
from .models import InstructionFile, Task

MAX_SIZE = 20 * 1024 * 1024  # bytes
PDF_MAGIC = b"%PDF-"


class InvalidFile(ValueError):
    """Not an acceptable PDF (the message says why)."""


def pdf_url(competition, task_pk):
    return reverse(
        "competitions:task_instructions_pdf", kwargs={"slug": competition.slug, "task_pk": task_pk}
    )


def _own(task, has_file, competition):
    if has_file:
        return pdf_url(competition, task.pk)
    return entry.web_link(task.instructions_url)


def links(competition, tasks):
    """``{task pk: href}`` for ``tasks`` (series tasks); "" when there are none."""
    tasks = list(tasks)
    checkpoint_ids = {t.checkpoint_id for t in tasks if t.checkpoint_id}
    templates = {
        t.checkpoint_id: t
        for t in Task.all_objects.filter(checkpoint__in=checkpoint_ids, series__isnull=True)
    }
    ids = [t.pk for t in tasks] + [t.pk for t in templates.values()]
    with_file = set(InstructionFile.objects.filter(task__in=ids).values_list("task", flat=True))
    result = {}
    for task in tasks:
        href = _own(task, task.pk in with_file, competition)
        template = templates.get(task.checkpoint_id)
        if not href and template is not None:
            href = _own(template, template.pk in with_file, competition)
        result[task.pk] = href
    return result


def link(competition, task):
    return links(competition, [task])[task.pk]


def inherited(competition, task):
    """The checkpoint's instructions a series task falls back to ("" if none)."""
    if task.series_id is None or task.checkpoint_id is None:
        return ""
    template = task.checkpoint.template
    has_file = InstructionFile.objects.filter(task=template).exists()
    return _own(template, has_file, competition)


def check_pdf(upload):
    """The upload's bytes if it is a PDF of acceptable size."""
    if upload.size > MAX_SIZE:
        raise InvalidFile(
            _("The file is too large (at most %(mb)s MB).") % {"mb": MAX_SIZE // (1024 * 1024)}
        )
    data = upload.read()
    if not data.startswith(PDF_MAGIC):
        raise InvalidFile(_("Only PDF files can be uploaded."))
    return data


@transaction.atomic
def save_pdf(task, name, data):
    InstructionFile.objects.update_or_create(
        task=task, defaults={"name": name[:200], "data": data, "size": len(data)}
    )
    _changed(task)


@transaction.atomic
def remove_pdf(task):
    InstructionFile.objects.filter(task=task).delete()
    _changed(task)


def _changed(task):
    competition = task.series.competition if task.series_id else task.checkpoint.competition
    bump_data_version(competition)
