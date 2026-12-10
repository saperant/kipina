from django import forms
from django.contrib.auth import get_user_model
from django.utils.text import capfirst
from django.utils.translation import gettext_lazy as _
from django.utils.translation import ngettext

from .models import AccessCode, Competition, Patrol, Role, Series, Task

User = get_user_model()


class CompetitionForm(forms.ModelForm):
    class Meta:
        model = Competition
        fields = ["name", "slug", "date_text", "place", "results_public", "scoring_rules"]
        help_texts = {"slug": _("Used in web addresses. Letters, numbers, hyphens.")}
        widgets = {"scoring_rules": forms.RadioSelect}


class EntryModeForm(forms.ModelForm):
    class Meta:
        model = Competition
        fields = ["entry_mode"]
        widgets = {"entry_mode": forms.RadioSelect}


class TaskChoiceField(forms.ModelMultipleChoiceField):
    def label_from_instance(self, task):
        return f"{task.series.name}: {task.number}. {task.name}"


def competition_tasks(competition):
    """The competition's series tasks, in series and task order, for choosing."""
    return (
        Task.objects.filter(series__competition=competition)
        .select_related("series")
        .order_by("series__position", "series__pk", "number", "pk")
    )


def task_checkboxes(field, competition):
    field.queryset = competition_tasks(competition)
    field.widget = forms.CheckboxSelectMultiple(choices=field.choices)
    field.required = False


class AddMemberForm(forms.Form):
    """Add an existing user by username/email, or invite a new one by email."""

    identifier = forms.CharField(
        label=_("Username or email address"),
        max_length=254,
    )
    role = forms.ChoiceField(label=_("Role"))
    tasks = TaskChoiceField(
        label=_("Tasks"),
        queryset=Task.objects.none(),
        help_text=_("Judges only: limit result entry to these tasks. None selected = all tasks."),
    )

    def __init__(self, *args, roles, competition, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["role"].choices = [(r.value, r.label) for r in roles]
        if Role.JUDGE in roles:
            self.fields["role"].initial = Role.JUDGE
        task_checkboxes(self.fields["tasks"], competition)

    def clean_identifier(self):
        identifier = self.cleaned_data["identifier"].strip()
        user = None
        if "@" in identifier:  # an email address first: older usernames may contain "@"
            user = User.objects.filter(email__iexact=identifier).first()
        if user is None:
            user = User.objects.filter(username=identifier).first()
        if user is None and "@" in identifier:
            forms.EmailField().clean(identifier)  # validate email syntax
        if user is None and "@" not in identifier:
            raise forms.ValidationError(
                _("No user with this username. Enter an email address to send an invitation.")
            )
        self.cleaned_data["user"] = user
        return identifier

    def clean(self):
        cleaned = super().clean()
        if cleaned.get("tasks") and cleaned.get("role") != Role.JUDGE:
            self.add_error("tasks", _("Only judges can be limited to tasks."))
        return cleaned


class MemberTasksForm(forms.Form):
    tasks = TaskChoiceField(
        label=_("Tasks"),
        queryset=Task.objects.none(),
        help_text=_("The judge may enter results for these tasks only. None selected = all tasks."),
    )

    def __init__(self, *args, competition, **kwargs):
        super().__init__(*args, **kwargs)
        task_checkboxes(self.fields["tasks"], competition)


class ChangeRoleForm(forms.Form):
    role = forms.ChoiceField(label=_("Role"))

    def __init__(self, *args, roles, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["role"].choices = [(r.value, r.label) for r in roles]


class AccessCodeForm(forms.ModelForm):
    class Meta:
        model = AccessCode
        fields = ["label", "role", "tasks", "expires_at"]
        widgets = {"expires_at": forms.DateTimeInput(attrs={"type": "datetime-local"})}
        help_texts = {"expires_at": _("Leave empty for no expiry. You can always revoke a code.")}
        field_classes = {"tasks": TaskChoiceField}

    def __init__(self, *args, competition, **kwargs):
        super().__init__(*args, **kwargs)
        task_checkboxes(self.fields["tasks"], competition)


class RedeemCodeForm(forms.Form):
    code = forms.CharField(label=_("Access code"), max_length=40)

    def clean_code(self):
        code = AccessCode.find_usable(self.cleaned_data["code"])
        if code is None:
            raise forms.ValidationError(_("This code is not valid or has expired."))
        self.cleaned_data["access_code"] = code
        return self.cleaned_data["code"]


class ImportForm(forms.Form):
    file = forms.FileField(
        label=_("Kipa backup file"),
        help_text=_("The XML file saved from old Kipa (Tallenna kisa)."),
    )
    name = forms.CharField(
        label=_("Name"),
        max_length=200,
        required=False,
        help_text=_("Leave empty to use the file name."),
    )
    slug = forms.SlugField(
        label=_("Short name"),
        max_length=60,
        required=False,
        help_text=_("Used in web addresses. Leave empty to make one from the name."),
    )
    results_public = forms.BooleanField(label=_("Results are public"), required=False)

    def clean(self):
        cleaned = super().clean()
        from django.utils.text import slugify

        upload = cleaned.get("file")
        name = cleaned.get("name") or (
            upload.name.split(".")[0].replace("_", " ") if upload else ""
        )
        slug = cleaned.get("slug") or slugify(name)
        if not slug:
            self.add_error("slug", _("Give a short name."))
        elif Competition.objects.filter(slug=slug).exists():
            self.add_error("slug", _("A competition with this short name already exists."))
        if upload and upload.size > 50 * 1024 * 1024:
            self.add_error("file", _("The file is too large."))
        return cleaned


class SeriesForm(forms.ModelForm):
    """Series name and tie-break tasks.

    Tie-breaks keep legacy semantics (the task's *position* in the series'
    task list), but users pick a task from a list instead of typing a number.
    """

    class Meta:
        model = Series
        fields = ["name", "tie_break_1", "tie_break_2", "tie_break_3"]

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        tasks = list(self.instance.tasks.all()) if self.instance.pk else []
        choices = [("", "—")] + [
            (position, f"{task.number}. {task.name}")
            for position, task in enumerate(tasks, start=1)
        ]
        for name in ("tie_break_1", "tie_break_2", "tie_break_3"):
            self.fields[name] = forms.TypedChoiceField(
                label=self.fields[name].label,
                choices=choices,
                coerce=int,
                empty_value=None,
                required=False,
            )
        self.fields["tie_break_1"].help_text = _(
            "Equal totals are ordered by these tasks' points, in this order."
        )


class TieBreakForm(SeriesForm):
    """Only a series' tie-break tasks (the competition definition page)."""

    class Meta(SeriesForm.Meta):
        fields = ["tie_break_1", "tie_break_2", "tie_break_3"]


class PatrolForm(forms.ModelForm):
    class Meta:
        model = Patrol
        fields = [
            "number",
            "name",
            "group",
            "district",
            "dropped_out_from",
            "outside_from",
            "absent",
        ]

    def __init__(self, *args, series, **kwargs):
        super().__init__(*args, **kwargs)
        self.series = series
        if self.instance.pk:  # an existing patrol can move to another series
            self.fields["series"] = forms.ModelChoiceField(
                label=capfirst(_("series")),
                queryset=series.competition.series.all(),
                initial=series,
                empty_label=None,
                required=False,
                help_text=_(
                    "Moving keeps the number. Results move to the same tasks of the new series."
                ),
            )
            self.fields["confirm_move"] = forms.BooleanField(
                required=False, widget=forms.HiddenInput
            )
            self.order_fields(["series"])

    def target_series(self):
        return self.cleaned_data.get("series") or self.series

    def clean(self):
        cleaned = super().clean()
        number = cleaned.get("number")
        if number is None:
            return cleaned
        target = self.target_series()
        clash = Patrol.all_objects.filter(series=target, number=number).exclude(pk=self.instance.pk)
        if clash.exists():
            field = "series" if target != self.series else "number"
            self.add_error(
                field,
                _("Series %(series)s already has a patrol with number %(number)s.")
                % {"series": target.name, "number": number},
            )
        return cleaned

    def ask_to_confirm_move(self, lost):
        """Show the confirmation checkbox: moving would delete ``lost`` results."""
        self.fields["confirm_move"].widget = forms.CheckboxInput()
        self.fields["confirm_move"].label = ngettext(
            "Delete %(count)s result that the new series has no task for",
            "Delete %(count)s results that the new series has no tasks for",
            lost,
        ) % {"count": lost}
        self.add_error(
            "confirm_move",
            _("Tick the confirmation to move the patrol anyway."),
        )


class PatrolStatusForm(PatrolForm):
    """A patrol's "outside the competition" and "dropped out" task and its
    "did not arrive" mark, for the compact patrol table of the competition
    definition page.

    The task is chosen from the series' tasks by number (the stored value);
    a number with no task (e.g. from an old backup) stays choosable."""

    class Meta(PatrolForm.Meta):
        fields = ["absent", "outside_from", "dropped_out_from"]

    task_fields = ("outside_from", "dropped_out_from")

    def __init__(self, *args, series, tasks, **kwargs):
        super().__init__(*args, series=series, **kwargs)
        self.fields.pop("series", None)  # moving is done on the patrol's own page
        self.fields.pop("confirm_move", None)
        choices = [(t.number, f"{t.number}. {t.name}") for t in tasks]
        for name in self.task_fields:
            current = getattr(self.instance, name)
            options = list(choices)
            if current is not None and current not in {n for n, _label in choices}:
                options.append((current, str(current)))
            self.fields[name] = forms.TypedChoiceField(
                label=self.fields[name].label,
                choices=[("", "—"), *sorted(options)],
                coerce=int,
                empty_value=None,
                required=False,
            )
        for name in self.Meta.fields:
            self.fields[name].widget.attrs["aria-label"] = _("Patrol %(number)s: %(field)s") % {
                "number": self.instance.number,
                "field": self.fields[name].label,
            }


class ReplaceForm(forms.Form):
    file = forms.FileField(
        label=_("Backup file"),
        help_text=_("An XML backup saved from Kipinä or old Kipa."),
    )
    confirm = forms.BooleanField(
        label=_("Replace all series, patrols, tasks and results of this competition"),
    )
