"""Creating, editing, copying and deleting tasks (see task_editor.py)."""

import re

from django import forms
from django.contrib import messages
from django.db import transaction
from django.db.models import Max
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils.translation import gettext as _
from django.utils.translation import gettext_lazy

from . import entry, trials
from . import task_editor as te
from .access import Perm
from .cache import bump_data_version
from .decorators import competition_view
from .models import (
    InputDefinition,
    InputValue,
    Parameter,
    Series,
    SubTask,
    Task,
    TrialExpectation,
)
from .results import scoring_model
from .trial_views import task_trials_context


class TaskForm(forms.ModelForm):
    class Meta:
        model = Task
        fields = ["number", "name", "short_name", "max_points", "formula", "instructions_url"]
        help_texts = {
            "name": gettext_lazy("Letters, numbers, spaces and _."),
            "short_name": gettext_lazy("Shown as the column heading in results, if given."),
            "max_points": gettext_lazy("Points above this are flagged and not counted."),
            "formula": gettext_lazy(
                "How the sub-tasks make the task's points: ss = their sum, or e.g. (a+b)*c."
            ),
            "instructions_url": gettext_lazy("A link to the task instructions (optional)."),
        }
        widgets = {
            "formula": forms.TextInput(
                attrs={"class": "formula", "spellcheck": "false", "autocomplete": "off"}
            ),
        }

    def __init__(self, *args, series, **kwargs):
        super().__init__(*args, **kwargs)
        self.series = series
        self.fields["formula"].required = False

    def clean_name(self):
        name = self.cleaned_data["name"].strip()
        # As in old Kipa: names are used in formulas (task key = name without spaces).
        if name != self.instance.name and not re.fullmatch(r"\w[\w ]*", name):
            raise forms.ValidationError(_("Use letters, numbers, spaces and _."))
        if name == self.instance.name:
            return name  # old competitions may have duplicates; don't block other edits
        key = name.replace(" ", "").lower()
        others = self.series.tasks.exclude(pk=self.instance.pk)
        if any(t.name.replace(" ", "").replace("!", "").lower() == key for t in others):
            raise forms.ValidationError(_("The series already has a task with this name."))
        return name

    def clean_max_points(self):
        text = self.cleaned_data["max_points"].strip()
        if not text:
            return ""
        try:
            value = entry.parse("piste", text)
        except entry.InvalidValue:
            value = None
        if value is None or value in entry.MARKERS:
            raise forms.ValidationError(_("Enter a number."))
        return value

    def clean_formula(self):
        formula = (self.cleaned_data.get("formula") or "").strip().lower() or "ss"
        if not re.fullmatch(r"[\w\s.+\-*/(),\[\]]+", formula):
            raise forms.ValidationError(_("The formula contains characters that are not allowed."))
        return formula

    def clean_instructions_url(self):
        url = self.cleaned_data["instructions_url"].strip()
        if url and not url.startswith(("http://", "https://")):
            raise forms.ValidationError(_("The link must start with http:// or https://."))
        return url


class SubTaskForm(forms.Form):
    id = forms.IntegerField(required=False, widget=forms.HiddenInput)
    kind = forms.ChoiceField(label=gettext_lazy("Type"), choices=te.KINDS)
    formula = forms.CharField(
        label=gettext_lazy("Formula"),
        required=False,
        widget=forms.Textarea(attrs={"rows": 2, "spellcheck": "false", "class": "formula"}),
    )
    parameters = forms.CharField(
        label=gettext_lazy("Parameters"),
        required=False,
        help_text=gettext_lazy("One per line: name = value"),
        widget=forms.Textarea(attrs={"rows": 6, "spellcheck": "false", "class": "formula"}),
    )
    best_mode = forms.ChoiceField(
        label=gettext_lazy("Full points for"),
        choices=[
            ("max", gettext_lazy("the largest result")),
            ("min", gettext_lazy("the smallest result")),
            ("fixed", gettext_lazy("a fixed result")),
        ],
        widget=forms.RadioSelect,
    )
    best_value = forms.CharField(label=gettext_lazy("Fixed full points result"), required=False)
    points = forms.CharField(label=gettext_lazy("Points"), required=False)
    zero_mode = forms.ChoiceField(
        label=gettext_lazy("Zero points for"),
        choices=[
            ("median", gettext_lazy("factor × median of the patrols' results")),
            ("fixed", gettext_lazy("a fixed result")),
        ],
        widget=forms.RadioSelect,
    )
    zero_factor = forms.CharField(
        label=gettext_lazy("Factor"),
        required=False,
        help_text=gettext_lazy("Usually 1.5 when the smallest is best, 0.5 when the largest."),
    )
    zero_value = forms.CharField(label=gettext_lazy("Fixed zero points result"), required=False)
    estimate = forms.BooleanField(
        label=gettext_lazy("Estimation: the closer to the correct answer, the better"),
        required=False,
    )
    correct = forms.CharField(label=gettext_lazy("Correct answer"), required=False)
    remove = forms.BooleanField(label=gettext_lazy("Remove this sub-task"), required=False)

    def data_object(self):
        d = self.cleaned_data
        return te.SubTaskData(
            id=d.get("id"),
            kind=d["kind"],
            formula=d.get("formula", ""),
            parameters=d.get("parameters", ""),
            best_mode=d["best_mode"],
            best_value=d.get("best_value", ""),
            points=d.get("points", ""),
            zero_mode=d["zero_mode"],
            zero_factor=d.get("zero_factor", ""),
            zero_value=d.get("zero_value", ""),
            estimate=d.get("estimate", False),
            correct=d.get("correct", ""),
        )


class InputForm(forms.Form):
    id = forms.IntegerField(required=False, widget=forms.HiddenInput)
    label = forms.CharField(
        label=gettext_lazy("Description"),
        required=False,
        max_length=255,
        widget=forms.TextInput(attrs={"aria-label": gettext_lazy("Description")}),
    )
    kind = forms.ChoiceField(
        label=gettext_lazy("Type"),
        choices=InputDefinition.KINDS,
        widget=forms.Select(attrs={"aria-label": gettext_lazy("Type")}),
    )


def _initial(data):
    return {
        "id": data.id,
        "kind": data.kind,
        "formula": data.formula,
        "parameters": data.parameters,
        "best_mode": data.best_mode,
        "best_value": data.best_value,
        "points": data.points,
        "zero_mode": data.zero_mode,
        "zero_factor": data.zero_factor,
        "zero_value": data.zero_value,
        "estimate": data.estimate,
        "correct": data.correct,
    }


def _blocks_from_data(items, removed=(), extra_rows=None):
    """Unbound forms for a list of SubTaskData.

    Each sub-task gets its inputs plus blank rows (at least two rows, so
    switching to a two-input type works); ``extra_rows`` = {index: count}.
    """
    extra_rows = extra_rows or {}
    blocks = []
    for i, data in enumerate(items):
        rows = list(data.inputs)
        blank = max(2, len(rows) + 1) - len(rows) + extra_rows.get(i, 0)
        rows += [te.InputData() for _ in range(blank)]
        initial = _initial(data) | {"remove": i in removed}
        blocks.append(
            {
                "form": SubTaskForm(prefix=f"s{i}", initial=initial),
                "inputs": [
                    InputForm(
                        prefix=f"s{i}-i{j}", initial={"id": r.id, "kind": r.kind, "label": r.label}
                    )
                    for j, r in enumerate(rows)
                ],
                "errors": [],
                "name": te.NAMES[i],
            }
        )
    return blocks


def _count(post, name, maximum=60):
    try:
        return max(0, min(maximum, int(post.get(name, 0))))
    except ValueError:
        return 0


def _blocks_from_post(post):
    blocks = []
    for i in range(_count(post, "subtask_count")):
        form = SubTaskForm(post, prefix=f"s{i}")
        inputs = [
            InputForm(post, prefix=f"s{i}-i{j}")
            for j in range(_count(post, f"s{i}-input_count", 52))
        ]
        blocks.append({"form": form, "inputs": inputs, "errors": [], "name": te.NAMES[i]})
    return blocks


def _post_items(blocks):
    """SubTaskData from posted forms, keeping only the filled input rows."""
    items, removed = [], set()
    for i, block in enumerate(blocks):
        form = block["form"]
        if not form.is_valid():
            data = te.SubTaskData()
        else:
            data = form.data_object()
            if form.cleaned_data.get("remove"):
                removed.add(i)
        data.inputs = [
            te.InputData(f.cleaned_data.get("id"), f.cleaned_data["kind"], f.cleaned_data["label"])
            for f in block["inputs"]
            if f.is_valid() and (f.cleaned_data["label"].strip() or f.cleaned_data.get("id"))
        ]
        items.append(data)
    return items, removed


def _render(request, competition, access, series, task, task_form, blocks, **extra):
    if task is not None:
        task.series.competition = competition
        extra.update(task_trials_context(task))
    return render(
        request,
        "competitions/task_form.html",
        {
            "competition": competition,
            "access": access,
            "series": series,
            "task": task,
            "form": task_form,
            "blocks": blocks,
            "names": te.NAMES,
            **extra,
        },
    )


def _trial_preview(series, model_task, task):
    """Test patrols' points with the edited task: [(patrol, current, new, expected, check)]."""
    if not series.trial_patrols.exists():
        return []
    model = trials.trial_model(series)
    rows = te.preview(model, 0, model_task, replace_id=task.pk if task else None)
    expected = {}
    if task is not None:
        expected = dict(
            TrialExpectation.objects.filter(task=task).values_list("patrol_id", "points")
        )
    return [
        (
            patrol,
            current,
            new,
            entry.display("piste", expected.get(patrol.id, "")),
            trials.matches(expected.get(patrol.id, ""), new),
        )
        for patrol, current, new in rows
    ]


def _values_lost(task, keep_subtasks, keep_inputs):
    """Entered values in sub-tasks and inputs that saving would delete."""
    if task is None:
        return 0
    return (
        InputValue.objects.filter(definition__subtask__task=task)
        .exclude(definition__subtask__in=keep_subtasks, definition__in=keep_inputs)
        .count()
    )


def _process(request, competition, access, series, task):
    post = request.POST
    action = post.get("action", "save")
    task_form = TaskForm(post, instance=task, series=series)
    blocks = _blocks_from_post(post)

    if action == "add-subtask" or action.startswith("add-inputs-"):
        items, removed = _post_items(blocks)
        extra = {}
        if action == "add-subtask":
            items.append(te.SubTaskData())
        else:
            suffix = action.removeprefix("add-inputs-")
            if suffix.isdigit():
                extra[int(suffix)] = 3
        blocks = _blocks_from_data(items, removed, extra)
        return _render(request, competition, access, series, task, task_form, blocks)

    valid = task_form.is_valid()
    existing = {}
    if task is not None:
        existing = {st.pk: st for st in task.subtasks.prefetch_related("parameters", "inputs")}
    prepared = []  # (block, existing subtask, Stored, parameters)
    position = 0
    for block in blocks:
        form = block["form"]
        input_forms = block["inputs"]
        if not form.is_valid() or not all(f.is_valid() for f in input_forms):
            valid = False
            block["errors"].append(_("Check the fields of this sub-task."))
            continue
        if form.cleaned_data.get("remove"):
            continue
        data = form.data_object()
        data.inputs = [
            te.InputData(f.cleaned_data.get("id"), f.cleaned_data["kind"], f.cleaned_data["label"])
            for f in input_forms
        ]
        old = existing.get(data.id)
        if data.id is not None and old is None:
            data.id = None  # not this task's sub-task: treat as new
        try:
            stored = te.to_stored(data, old)
        except te.Invalid as exc:
            valid = False
            block["errors"].append(str(exc))
            continue
        old_inputs = {i.pk for i in old.inputs.all()} if old else set()
        for item in stored.inputs:
            if item.id not in old_inputs:
                item.id = None
        old_params = [(p.name, p.value) for p in old.parameters.all()] if old else []
        prepared.append(
            (block, old, stored, te.merged_parameters(stored, old_params), te.NAMES[position])
        )
        position += 1

    if valid and not prepared:
        valid = False
        messages.error(request, _("A task needs at least one sub-task."))

    rows = None
    trial_rows = None
    full_formula = ""
    if valid:
        fields = task_form.cleaned_data
        model_task = te.model_task(
            fields,
            [(name, stored, params) for _b, _o, stored, params, name in prepared],
            task_id=task.pk if task else None,
        )
        error = te.formula_error(model_task)
        if error:
            valid = False
            task_form.add_error(None, _("The formula has an error: %(error)s") % {"error": error})
        else:
            model = scoring_model(competition, [series])
            rows = te.preview(model, 0, model_task, replace_id=task.pk if task else None)
            full_formula = te.task_formula(model_task)
            trial_rows = _trial_preview(series, model_task, task)

    lost = 0
    if valid and task is not None:
        keep_subtasks = [old.pk for _b, old, *_ in prepared if old is not None]
        keep_inputs = [i.id for _b, _o, stored, *_ in prepared for i in stored.inputs if i.id]
        lost = _values_lost(task, keep_subtasks, keep_inputs)

    if not valid or action == "preview" or (lost and not post.get("confirm_delete")):
        if valid and lost and action != "preview":
            messages.warning(
                request,
                _(
                    "Saving would delete %(count)s entered values of removed inputs. "
                    "Tick the confirmation to save anyway."
                )
                % {"count": lost},
            )
        return _render(
            request,
            competition,
            access,
            series,
            task,
            task_form,
            blocks,
            preview_rows=rows,
            full_formula=full_formula,
            trial_rows=trial_rows,
            lost=lost,
        )

    with transaction.atomic():
        task = _save(task_form, series, prepared)
    bump_data_version(competition)
    messages.success(request, _("Task %(name)s saved.") % {"name": task.name})
    if action == "save-new":
        return redirect("competitions:task_create", slug=competition.slug, series_pk=series.pk)
    return redirect("competitions:task_edit", slug=competition.slug, task_pk=task.pk)


def _save(task_form, series, prepared):
    task = task_form.save(commit=False)
    task.series = series
    task.save()
    kept = []
    for _block, old, stored, params, name in prepared:
        subtask = old or SubTask(task=task)
        subtask.name = name
        subtask.kind = stored.kind
        subtask.formula = stored.formula
        subtask.save()
        kept.append(subtask.pk)
        # parameters: rewrite in order (order matters for substitution)
        current = list(subtask.parameters.all()) if old else []
        if [(p.name, p.value) for p in current] != params:
            subtask.parameters.all().delete()
            Parameter.objects.bulk_create(
                [Parameter(subtask=subtask, name=n, value=v) for n, v in params]
            )
        keep_inputs = []
        old_inputs = {i.pk: i for i in subtask.inputs.all()} if old else {}
        for index, item in enumerate(stored.inputs):
            definition = old_inputs.get(item.id) or InputDefinition(subtask=subtask)
            definition.name = te.NAMES[index]
            definition.kind = item.kind
            definition.label = item.label
            definition.save()
            keep_inputs.append(definition.pk)
        subtask.inputs.exclude(pk__in=keep_inputs).delete()
    task.subtasks.exclude(pk__in=kept).delete()
    return task


@competition_view(Perm.EDIT_SETUP)
def task_create(request, competition, access, series_pk):
    series = get_object_or_404(Series, pk=series_pk, competition=competition)
    series.competition = competition
    if request.method == "POST":
        return _process(request, competition, access, series, None)
    number = (series.tasks.aggregate(m=Max("number"))["m"] or 0) + 1
    task_form = TaskForm(initial={"number": number, "formula": "ss"}, series=series)
    blocks = _blocks_from_data([te.SubTaskData()])
    return _render(request, competition, access, series, None, task_form, blocks)


@competition_view(Perm.EDIT_SETUP)
def task_edit(request, competition, access, task_pk):
    task = get_object_or_404(Task, pk=task_pk, series__competition=competition)
    series = task.series
    series.competition = competition
    if request.method == "POST":
        return _process(request, competition, access, series, task)
    task_form = TaskForm(instance=task, series=series)
    subtasks = task.subtasks.prefetch_related("parameters", "inputs")
    blocks = _blocks_from_data([te.from_subtask(st) for st in subtasks])
    return _render(request, competition, access, series, task, task_form, blocks)


@competition_view(Perm.EDIT_SETUP)
def task_delete(request, competition, access, task_pk):
    task = get_object_or_404(Task, pk=task_pk, series__competition=competition)
    values = InputValue.objects.filter(definition__subtask__task=task).count()
    if request.method == "POST":
        series = task.series
        name = task.name
        task.delete()
        bump_data_version(competition)
        messages.success(request, _("Task %(name)s deleted.") % {"name": name})
        return redirect("competitions:series_tasks", slug=competition.slug, series_pk=series.pk)
    return render(
        request,
        "competitions/setup_delete.html",
        {
            "competition": competition,
            "access": access,
            "object": task,
            "title": _("Delete task %(name)s?") % {"name": task},
            "warning": _("This also deletes %(count)s entered values.") % {"count": values}
            if values
            else "",
            "cancel": reverse(
                "competitions:task_edit", kwargs={"slug": competition.slug, "task_pk": task.pk}
            ),
        },
    )


class CopyTasksForm(forms.Form):
    tasks = forms.ModelMultipleChoiceField(
        queryset=Task.objects.none(), widget=forms.CheckboxSelectMultiple, label=""
    )

    def __init__(self, *args, competition, target, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["tasks"].queryset = (
            Task.objects.filter(series__competition=competition)
            .exclude(series=target)
            .select_related("series")
            .order_by("series__position", "series__pk", "number", "pk")
        )
        self.fields["tasks"].label_from_instance = lambda t: f"{t.series.name}: {t}"


def copy_task(task, target):
    """Copy a task's definition (not its results) into another series."""
    subtasks = list(task.subtasks.prefetch_related("parameters", "inputs"))
    task.pk = None
    task.series = target
    task.verified = False
    task.legacy_id = None
    task.save()
    for subtask in subtasks:
        parameters = list(subtask.parameters.all())
        inputs = list(subtask.inputs.all())
        subtask.pk = None
        subtask.task = task
        subtask.legacy_id = None
        subtask.save()
        Parameter.objects.bulk_create(
            [Parameter(subtask=subtask, name=p.name, value=p.value) for p in parameters]
        )
        InputDefinition.objects.bulk_create(
            [
                InputDefinition(subtask=subtask, name=i.name, kind=i.kind, label=i.label)
                for i in inputs
            ]
        )
    return task


@competition_view(Perm.EDIT_SETUP)
def task_copy(request, competition, access, series_pk):
    target = get_object_or_404(Series, pk=series_pk, competition=competition)
    form = CopyTasksForm(request.POST or None, competition=competition, target=target)
    if form.is_valid():
        existing = {t.name.replace(" ", "").lower() for t in target.tasks.all()}
        copied, skipped = 0, []
        with transaction.atomic():
            for task in form.cleaned_data["tasks"]:
                key = task.name.replace(" ", "").lower()
                if key in existing:
                    skipped.append(task.name)
                    continue
                copy_task(task, target)
                existing.add(key)
                copied += 1
        bump_data_version(competition)
        messages.success(request, _("Copied %(count)s tasks.") % {"count": copied})
        if skipped:
            messages.warning(
                request,
                _("Not copied, the series already has a task with the same name: %(names)s")
                % {"names": ", ".join(skipped)},
            )
        return redirect("competitions:series_tasks", slug=competition.slug, series_pk=target.pk)
    return render(
        request,
        "competitions/task_copy.html",
        {"competition": competition, "access": access, "series": target, "form": form},
    )
