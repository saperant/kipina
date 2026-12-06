"""Pages for importing patrols from a registration list (see patrol_import.py)."""

import base64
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
from .spreadsheet import SpreadsheetError, csv_table, detect_csv, is_text, xlsx_table

SESSION_KEY = "patrol-import"
MAX_UPLOAD = 10 * 1024 * 1024
MAX_TEXT = 2 * 1024 * 1024  # a CSV file is kept in the session as it is
MAX_NOTICES = 20  # replaced patrols listed after the import
FORMAT_FIELDS = ["encoding", "delimiter", "quote", "skip"]


class UploadForm(forms.Form):
    file = forms.FileField(
        label=gettext_lazy("Registration list"),
        required=False,
        help_text=gettext_lazy(
            "A CSV file or an Excel workbook (.xlsx), e.g. exported from Kuksa."
        ),
    )
    text = forms.CharField(
        label=gettext_lazy("Or paste the rows here"),
        required=False,
        strip=False,
        max_length=MAX_TEXT,
        widget=forms.Textarea(attrs={"rows": 8, "wrap": "off", "class": "import-paste"}),
        help_text=gettext_lazy(
            "Select the cells in Excel or another spreadsheet program, copy them and paste here."
        ),
    )

    def clean(self):
        cleaned = super().clean()
        if self.errors:
            return cleaned
        pasted = bool(cleaned["text"].strip())
        if pasted and cleaned["file"]:
            raise forms.ValidationError(_("Choose a file or paste the rows, not both."))
        if not pasted and not cleaned["file"]:
            raise forms.ValidationError(_("Choose a file or paste the rows."))
        return cleaned


def _letter(index):
    letters = ""
    index += 1
    while index:
        index, rest = divmod(index - 1, 26)
        letters = string.ascii_uppercase[rest] + letters
    return letters


class FormatForm(forms.Form):
    """How the file is read: as in a spreadsheet program's text import."""

    encoding = forms.ChoiceField(
        label=gettext_lazy("Character encoding"),
        choices=[
            ("utf-8", "UTF-8"),
            ("cp1252", gettext_lazy("Western European (Windows-1252)")),
            ("utf-16", "UTF-16"),
        ],
    )
    delimiter = forms.ChoiceField(
        label=gettext_lazy("Separator"),
        choices=[
            ("semicolon", gettext_lazy("Semicolon (;)")),
            ("comma", gettext_lazy("Comma (,)")),
            ("tab", gettext_lazy("Tab")),
            ("space", gettext_lazy("Space")),
            ("pipe", gettext_lazy("Vertical bar (|)")),
        ],
    )
    quote = forms.ChoiceField(
        label=gettext_lazy("Text delimiter"),
        choices=[
            ("double", gettext_lazy('Double quote (")')),
            ("single", gettext_lazy("Single quote (')")),
            ("none", gettext_lazy("(none)")),
        ],
    )
    skip = forms.IntegerField(
        label=gettext_lazy("Rows to skip at the beginning"),
        min_value=0,
        help_text=gettext_lazy(
            "Title and header rows. The last skipped row names the columns below."
        ),
    )

    def __init__(self, *args, text, pasted=False, **kwargs):
        super().__init__(*args, **kwargs)
        if not text:  # an Excel workbook has only rows to skip
            for name in ("encoding", "delimiter", "quote"):
                del self.fields[name]
        elif pasted:  # pasted text has no encoding to choose
            del self.fields["encoding"]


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


def _read(stored, options):
    """The stored file's rows; a CSV file is read with ``options``."""
    if "table" in stored:
        return stored["table"]
    return csv_table(
        base64.b64decode(stored["data"]),
        encoding=options["encoding"],
        delimiter=options["delimiter"],
        quote=options["quote"],
    )


@competition_view(Perm.EDIT_SETUP)
def upload(request, competition, access):
    form = UploadForm(request.POST or None, request.FILES or None)
    if form.is_valid():
        upload, pasted = form.cleaned_data["file"], not form.cleaned_data["file"]
        text = pasted or is_text(upload.name)
        stored = {"competition": competition.pk, "file": "" if pasted else upload.name}
        try:
            if pasted:  # cells copied from a spreadsheet are tab-separated text
                data = form.cleaned_data["text"].encode()
            elif upload.size > (MAX_TEXT if text else MAX_UPLOAD):
                raise SpreadsheetError(_("The file is too large."))
            else:
                data = upload.read()
            if text:
                stored["data"] = base64.b64encode(data).decode("ascii")
                table = _read(stored, detect_csv(data))
            else:
                table = stored["table"] = xlsx_table(data)
            if not table:
                raise SpreadsheetError(_("The file has no patrols."))
        except SpreadsheetError as exc:
            form.add_error("text" if pasted else "file", str(exc))
        else:
            request.session[SESSION_KEY] = stored
            return redirect("competitions:patrol_import_columns", slug=competition.slug)
    return render(
        request,
        "competitions/patrol_import.html",
        {"competition": competition, "access": access, "form": form},
    )


def _notices(request, plan):
    """Tell what the import did; replaced information patrol by patrol."""
    messages.success(
        request,
        _(
            "%(created)s patrols added and %(updated)s updated. "
            "%(skipped)s were already in the competition and were skipped."
        )
        % {"created": plan.created, "updated": plan.updated, "skipped": plan.skipped},
    )
    conflicts = plan.conflicts
    for row in conflicts[:MAX_NOTICES]:
        parts = [f"{c.label.lower()} {c.old or '–'} → {c.new}" for c in row.changes]
        messages.warning(
            request,
            _("Row %(line)s, patrol %(number)s %(name)s: %(details)s")
            % {
                "line": row.line,
                "number": row.patrol.number if row.patrol else row.number or "",
                "name": row.name,
                "details": " ".join([", ".join(parts), *row.notes]).strip(),
            },
        )
    if len(conflicts) > MAX_NOTICES:
        messages.warning(
            request,
            _("…and %(count)s other rows with differing information.")
            % {"count": len(conflicts) - MAX_NOTICES},
        )
    if plan.errors:
        messages.warning(
            request,
            _("%(count)s rows with problems were skipped.") % {"count": len(plan.errors)},
        )


@competition_view(Perm.EDIT_SETUP)
def choose_columns(request, competition, access):
    stored = request.session.get(SESSION_KEY)
    if not stored or stored.get("competition") != competition.pk:
        return redirect("competitions:patrol_import", slug=competition.slug)
    text = "data" in stored
    detected = detect_csv(base64.b64decode(stored["data"])) if text else {}
    table = _read(stored, detected)
    detected["skip"] = min(header_row(table) + 1, len(table) - 1)
    pasted = text and not stored["file"]
    format_form = FormatForm(request.POST or None, text=text, pasted=pasted, initial=detected)
    options = detected
    if format_form.is_valid():
        try:
            reread_table = _read(stored, detected | format_form.cleaned_data)
            if not reread_table:
                raise SpreadsheetError(_("Can't read the file with these settings."))
        except SpreadsheetError as exc:
            format_form.add_error(None, str(exc))
        else:
            table, options = reread_table, detected | format_form.cleaned_data
            if options["skip"] >= len(table):
                options["skip"] = min(detected["skip"], len(table) - 1)
                format_form.add_error(
                    "skip", _("The file has only %(count)s rows.") % {"count": len(table)}
                )
    skip = options["skip"]
    header = table[skip - 1] if skip else []
    width = max(len(row) for row in table)

    # The page tells how the file was read when the columns were chosen: when
    # that changes, the columns are guessed again instead of imported blindly.
    read_as = ":".join(str(options[name]) for name in FORMAT_FIELDS if name in options)
    posted = request.method == "POST" and format_form.is_valid()
    reread = posted and (
        "reread" in request.POST or request.POST.get("read_as", read_as) != read_as
    )
    guess = guess_columns(header)
    if reread:
        if not guess:  # no headers to go by: keep the columns chosen
            guess = {
                name: request.POST[name]
                for name in FIELDS
                if request.POST.get(name, "").isdigit() and int(request.POST[name]) < width
            }
        guess["target"] = request.POST.get("target")
        guess["create_series"] = "create_series" in request.POST
    form = MappingForm(
        request.POST if posted and not reread else None,
        competition=competition,
        header=header + [""] * (width - len(header)),
        initial=guess,
    )
    plan = None
    # what the preview was made from: importing needs the same choices
    choices = "&".join(
        f"{name}={request.POST.get(name, '')}"
        for name in (*FORMAT_FIELDS, *FIELDS, "target", "create_series")
    )
    if form.is_valid():
        plan = plan_import(
            competition,
            table[skip:],
            form.columns(),
            series=form.cleaned_data["target"],
            create_series=form.cleaned_data["create_series"],
            first_line=skip + 1,
        )
        if "confirm" in request.POST and request.POST.get("previewed") == choices:
            apply_import(competition, plan)
            del request.session[SESSION_KEY]
            _notices(request, plan)
            return redirect(competition)
    first = 0 if skip <= 8 else skip - 3
    return render(
        request,
        "competitions/patrol_import_columns.html",
        {
            "competition": competition,
            "access": access,
            "format_form": format_form,
            "form": form,
            "file": stored["file"] or _("Pasted text"),
            "text": text,
            "read_as": read_as,
            "choices": choices,
            "letters": [_letter(i) for i in range(width)],
            "preview": [
                {
                    "line": index + 1,
                    "cells": table[index] + [""] * (width - len(table[index])),
                    "kind": "header" if index == skip - 1 else "skipped" if index < skip else "",
                }
                for index in range(first, min(skip + 5, len(table)))
            ],
            "plan": plan,
        },
    )
