"""Pages for importing patrols from a registration list (see patrol_import.py)."""

import string

from django import forms
from django.contrib import messages
from django.shortcuts import redirect, render
from django.utils.text import capfirst
from django.utils.translation import gettext as _
from django.utils.translation import gettext_lazy

from .access import Perm
from .decorators import competition_view
from .patrol_import import FIELDS, apply_import, guess_columns, header_row, plan_import
from .spreadsheet import SpreadsheetError, read_table

SESSION_KEY = "patrol-import"
MAX_UPLOAD = 10 * 1024 * 1024


class UploadForm(forms.Form):
    file = forms.FileField(
        label=gettext_lazy("Registration list"),
        help_text=gettext_lazy(
            "An Excel workbook (.xlsx) or a CSV file, e.g. exported from Kuksa."
        ),
    )


def _letter(index):
    letters = ""
    index += 1
    while index:
        index, rest = divmod(index - 1, 26)
        letters = string.ascii_uppercase[rest] + letters
    return letters


class MappingForm(forms.Form):
    def __init__(self, *args, competition, header, **kwargs):
        super().__init__(*args, **kwargs)
        choices = [("", _("(not in the file)"))] + [
            (str(i), f"{_letter(i)}: {text}" if text else _letter(i))
            for i, text in enumerate(header)
        ]
        labels = {
            "series": capfirst(_("series")),
            "number": _("Number"),
            "name": _("Name"),
            "group": _("Scout group"),
            "district": _("District"),
        }
        for name in FIELDS:
            self.fields[name] = forms.TypedChoiceField(
                label=labels[name],
                choices=choices,
                coerce=int,
                empty_value=None,
                required=name == "name",
            )
        self.fields["number"].help_text = _(
            "Without numbers the patrols get the next free numbers in their series."
        )
        self.fields["target"] = forms.ModelChoiceField(
            label=_("Series of all patrols"),
            queryset=competition.series.all(),
            required=False,
            help_text=_("When the file has no series column."),
        )
        self.fields["create_series"] = forms.BooleanField(
            label=_("Create the series that the competition does not have yet"),
            required=False,
        )

    def clean(self):
        cleaned = super().clean()
        if cleaned.get("series") is None and not cleaned.get("target"):
            self.add_error("target", _("Choose the series, or the column that has it."))
        used = [cleaned.get(name) for name in FIELDS if cleaned.get(name) is not None]
        if len(used) != len(set(used)):
            raise forms.ValidationError(_("Each column can be used for one field only."))
        return cleaned

    def columns(self):
        data = self.cleaned_data
        return {name: data[name] for name in FIELDS if data[name] is not None}


@competition_view(Perm.EDIT_SETUP)
def upload(request, competition, access):
    form = UploadForm(request.POST or None, request.FILES or None)
    if form.is_valid():
        upload = form.cleaned_data["file"]
        try:
            if upload.size > MAX_UPLOAD:
                raise SpreadsheetError(_("The file is too large."))
            table = read_table(upload.read(), upload.name)
            if len(table) < 2:
                raise SpreadsheetError(_("The file has no patrols."))
        except SpreadsheetError as exc:
            form.add_error("file", str(exc))
        else:
            request.session[SESSION_KEY] = {
                "competition": competition.pk,
                "file": upload.name,
                "table": table,
            }
            return redirect("competitions:patrol_import_columns", slug=competition.slug)
    return render(
        request,
        "competitions/patrol_import.html",
        {"competition": competition, "access": access, "form": form},
    )


@competition_view(Perm.EDIT_SETUP)
def choose_columns(request, competition, access):
    stored = request.session.get(SESSION_KEY)
    if not stored or stored.get("competition") != competition.pk:
        return redirect("competitions:patrol_import", slug=competition.slug)
    table = stored["table"]
    start = header_row(table)
    header, body = table[start], table[start + 1 :]
    form = MappingForm(
        request.POST or None, competition=competition, header=header, initial=guess_columns(header)
    )
    plan = None
    if form.is_valid():
        plan = plan_import(
            competition,
            body,
            form.columns(),
            series=form.cleaned_data["target"],
            create_series=form.cleaned_data["create_series"],
        )
        if "confirm" in request.POST:
            apply_import(competition, plan)
            del request.session[SESSION_KEY]
            messages.success(
                request,
                _("%(created)s patrols added and %(updated)s updated.")
                % {"created": plan.created, "updated": plan.updated},
            )
            if plan.errors:
                messages.warning(
                    request,
                    _("%(count)s rows with problems were skipped.") % {"count": len(plan.errors)},
                )
            return redirect(competition)
    width = max(len(row) for row in table)
    return render(
        request,
        "competitions/patrol_import_columns.html",
        {
            "competition": competition,
            "access": access,
            "form": form,
            "file": stored["file"],
            "letters": [_letter(i) for i in range(width)],
            "preview": [row + [""] * (width - len(row)) for row in table[start : start + 6]],
            "plan": plan,
        },
    )
