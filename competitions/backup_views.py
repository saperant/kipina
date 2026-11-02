"""Downloading a competition backup and replacing a competition from one."""

import io

from django.contrib import messages
from django.http import HttpResponse
from django.shortcuts import redirect, render
from django.utils import timezone
from django.utils.http import content_disposition_header
from django.utils.translation import gettext as _

from . import audit
from .access import Perm
from .backup import export_xml
from .decorators import competition_view
from .forms import ReplaceForm
from .importer import ImportError_, replace_from_backup


@competition_view(Perm.EDIT_SETUP)
def download(request, competition, access):
    buffer = io.BytesIO()
    export_xml(competition, buffer)
    response = HttpResponse(buffer.getvalue(), content_type="application/xml")
    stamp = timezone.localtime().strftime("%Y%m%d-%H%M")
    response["Content-Disposition"] = content_disposition_header(
        True, f"{competition.slug}-{stamp}.xml"
    )
    return response


@competition_view(Perm.MANAGE_COMPETITION)
def replace(request, competition, access):
    form = ReplaceForm(request.POST or None, request.FILES or None)
    problems = []
    if form.is_valid():
        try:
            upload = form.cleaned_data["file"]
            report = replace_from_backup(competition, upload.read())
        except ImportError_ as exc:
            messages.error(request, str(exc))
            problems = exc.problems
        else:
            audit.record_replace(request, access, competition, upload.name)
            messages.success(
                request,
                _(
                    "Replaced with %(series)s series, %(patrols)s patrols, %(tasks)s tasks and "
                    "%(inputs)s results. The results were checked to match the backup."
                )
                % report.counts,
            )
            for warning in report.warnings:
                messages.warning(request, warning)
            return redirect(competition)
    return render(
        request,
        "competitions/replace.html",
        {"competition": competition, "access": access, "form": form, "problems": problems},
    )
