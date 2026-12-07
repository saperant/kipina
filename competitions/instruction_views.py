"""Editing and showing task instructions (tehtäväkäsky): a link or a PDF."""

from django import forms
from django.contrib import messages
from django.db.models import Q
from django.http import HttpResponse
from django.shortcuts import get_object_or_404, redirect
from django.utils.http import content_disposition_header
from django.utils.translation import gettext as _
from django.utils.translation import gettext_lazy
from django.views.decorators.http import require_POST

from . import instructions
from .access import Perm
from .cache import bump_data_version
from .decorators import competition_view
from .models import InstructionFile, Task


class InstructionsForm(forms.Form):
    url = forms.CharField(
        label=gettext_lazy("Link"),
        max_length=500,
        required=False,
        help_text=gettext_lazy("A web address (http:// or https://), if there is no PDF."),
    )
    file = forms.FileField(
        label=gettext_lazy("PDF file"),
        required=False,
        widget=forms.ClearableFileInput(attrs={"accept": ".pdf,application/pdf"}),
        help_text=gettext_lazy("Drag the file here or choose it. Only PDF files."),
    )
    remove_file = forms.BooleanField(label=gettext_lazy("Remove the PDF"), required=False)

    def clean_url(self):
        url = self.cleaned_data["url"].strip()
        if url and not url.lower().startswith(("http://", "https://")):
            raise forms.ValidationError(_("The link must start with http:// or https://."))
        return url

    def clean_file(self):
        upload = self.cleaned_data.get("file")
        if not upload:
            return None
        try:
            return upload.name, instructions.check_pdf(upload)
        except instructions.InvalidFile as exc:
            raise forms.ValidationError(str(exc)) from exc


def _task(competition, task_pk):
    return get_object_or_404(
        Task.all_objects.select_related("series", "checkpoint"),
        Q(series__competition=competition) | Q(series=None, checkpoint__competition=competition),
        pk=task_pk,
    )


def _back(competition, task):
    if task.series_id is None:
        return redirect(
            "competitions:checkpoint_edit", slug=competition.slug, checkpoint_pk=task.checkpoint_id
        )
    return redirect("competitions:task_edit", slug=competition.slug, task_pk=task.pk)


def instructions_context(competition, task, form=None):
    """Context for ``_instructions.html`` on a task's or checkpoint's page."""
    file = InstructionFile.objects.filter(task=task).only("name", "size", "task").first()
    return {
        "instructions_task": task,
        "instructions_form": form or InstructionsForm(initial={"url": task.instructions_url}),
        "instructions_file": file,
        "instructions_pdf": instructions.pdf_url(competition, task.pk) if file else "",
        "instructions_inherited": instructions.inherited(competition, task),
    }


@require_POST
@competition_view(Perm.EDIT_SETUP)
def task_instructions(request, competition, access, task_pk):
    task = _task(competition, task_pk)
    form = InstructionsForm(request.POST, request.FILES)
    if not form.is_valid():
        for field, errors in form.errors.items():
            label = form.fields[field].label if field in form.fields else ""
            messages.error(request, f"{label}: {' '.join(errors)}" if label else " ".join(errors))
        return _back(competition, task)
    if task.instructions_url != form.cleaned_data["url"]:
        task.instructions_url = form.cleaned_data["url"]
        task.save(update_fields=["instructions_url"])
        bump_data_version(competition)
    if form.cleaned_data["file"]:
        instructions.save_pdf(task, *form.cleaned_data["file"])
    elif form.cleaned_data["remove_file"]:
        instructions.remove_pdf(task)
    messages.success(request, _("Task instructions saved."))
    return _back(competition, task)


@competition_view(Perm.VIEW_RESULTS)
def task_instructions_pdf(request, competition, access, task_pk):
    task = _task(competition, task_pk)
    file = get_object_or_404(InstructionFile, task=task)
    response = HttpResponse(bytes(file.data), content_type="application/pdf")
    name = "".join(c for c in file.name if c >= " ") or "instructions.pdf"  # no newlines
    response["Content-Disposition"] = content_disposition_header(False, name)
    response["X-Content-Type-Options"] = "nosniff"
    response["Cache-Control"] = "private, no-cache"
    return response
