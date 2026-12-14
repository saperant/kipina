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

from scoring.legacy_formula import readable_task_formula

from . import checkpoints, entry, trials
from . import task_editor as te
from .access import Perm
from .cache import bump_data_version
from .decorators import competition_view
from .instruction_views import instructions_context
from .models import (
    SHORT_NAME_RECOMMENDED,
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
        fields = ["name", "short_name", "max_points", "formula"]
        help_texts = {
            "name": gettext_lazy("Letters (ä, ö and å too), numbers, spaces and _."),
            "max_points": gettext_lazy("Points above this are flagged and not counted."),
            "formula": gettext_lazy(
                "How the sub-tasks make the task's points: ss = their sum, or e.g. (a+b)*c."
            ),
        }
        widgets = {
            "formula": forms.TextInput(
                attrs={"class": "formula", "spellcheck": "false", "autocomplete": "off"}
            ),
        }

    def __init__(self, *args, series=None, checkpoint=None, **kwargs):
        super().__init__(*args, **kwargs)
        self.series = series
        self.checkpoint = checkpoint
        self.fields["formula"].required = False
        short_name = self.fields["short_name"]
        short_name.help_text = _(
            "Column heading in results (the name if empty). Recommended at most "
            "%(count)s characters, to keep the table narrow."
        ) % {"count": SHORT_NAME_RECOMMENDED}
        # static/js/kipina.js shows a character counter that warns above this
        short_name.widget.attrs.update(
            {
                "data-recommended-length": SHORT_NAME_RECOMMENDED,
                "data-length-warning": _("longer than recommended: the results table gets wider"),
            }
        )
        if self.instance.series_id and self.instance.checkpoint_id:
            # a checkpoint's task with own scoring: the rest follows the checkpoint
            for name in checkpoints.FOLLOWED:
                self.fields[name].disabled = True
                self.fields[name].help_text = _("Set in the task template.")

    def clean_name(self):
        name = self.cleaned_data["name"].strip()
        # As in old Kipa: names are used in formulas (task key = name without spaces).
        if name != self.instance.name and not re.fullmatch(r"\w[\w ]*", name):
            raise forms.ValidationError(_("Use letters, numbers, spaces and _."))
        if name == self.instance.name:
            return name  # old competitions may have duplicates; don't block other edits
        key = checkpoints.name_key(name)
        if self.checkpoint is not None:
            others = Task.all_objects.filter(
                checkpoint__competition=self.checkpoint.competition, series=None
            ).exclude(pk=self.instance.pk)
            if any(checkpoints.name_key(t.name) == key for t in others):
                raise forms.ValidationError(_("Another task template already has this name."))
            if self.checkpoint.pk:
                clash = checkpoints.name_conflicts(self.checkpoint, name)
                if clash:
                    raise forms.ValidationError(
                        _("These series already have a task with this name: %(series)s")
                        % {"series": ", ".join(clash)}
                    )
            return name
        # hidden tasks too: they can be taken into use again, and the task
        # order (checkpoints.arrange) requires unique names among all of them
        others = Task.all_objects.filter(series=self.series).exclude(pk=self.instance.pk)
        if any(checkpoints.name_key(t.name) == key for t in others):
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
        if formula != self.instance.formula:  # old competitions: don't block other edits
            try:
                te.check_commas(formula, _("Formula"))
            except te.Invalid as exc:
                raise forms.ValidationError(str(exc)) from None
        return formula


class TemplateForm(TaskForm):
    """A task template: the task fields and the optional checkpoint (place) number."""

    checkpoint_number = forms.IntegerField(
        label=gettext_lazy("Checkpoint"),
        min_value=1,
        required=False,
        help_text=gettext_lazy(
            "Optional: the number of the checkpoint where the task is done, for planning and "
            "checkpoint papers. A checkpoint can have several tasks."
        ),
    )

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        if self.checkpoint is not None and not self.is_bound:
            self.initial.setdefault("checkpoint_number", self.checkpoint.number)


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
            ("median", gettext_lazy("factor × the patrols' middle result (median)")),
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
    expected_count = forms.IntegerField(
        label=gettext_lazy("Expected total count"),
        required=False,
        min_value=1,
        help_text=gettext_lazy(
            "Count check: the count columns must add up to this for every patrol, e.g. the "
            "number of items on the sheet. Empty = no check. Doesn't affect points."
        ),
    )
    time_limit = forms.BooleanField(
        label=gettext_lazy("Time limit: overtime reduces the points"), required=False
    )
    time_mode = forms.ChoiceField(
        label=gettext_lazy("The time is entered as"),
        choices=te.TIME_MODE_CHOICES,
        required=False,
        initial="duration",
        widget=forms.RadioSelect,
    )
    allowed_time = forms.CharField(
        label=gettext_lazy("Allowed time"),
        required=False,
        help_text=gettext_lazy("h:mm:ss. Full points up to this time."),
        widget=forms.TextInput(attrs={"placeholder": "h:mm:ss"}),
    )
    zero_overtime = forms.CharField(
        label=gettext_lazy("Overtime that gives zero points"),
        required=False,
        help_text=gettext_lazy("mm:ss. Points fall linearly from full to zero over this time."),
        widget=forms.TextInput(attrs={"placeholder": "mm:ss"}),
    )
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
            expected_count=d.get("expected_count"),
            time_limit=d.get("time_limit", False),
            time_mode=d.get("time_mode") or "duration",
            allowed_time=d.get("allowed_time", ""),
            zero_overtime=d.get("zero_overtime", ""),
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
    counted = forms.BooleanField(
        label=gettext_lazy("Count column"),
        required=False,
        widget=forms.CheckboxInput(attrs={"aria-label": gettext_lazy("Count column")}),
    )

    def data_object(self):
        d = self.cleaned_data
        return te.InputData(d.get("id"), d["kind"], d["label"], d.get("counted", False))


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
        "expected_count": data.expected_count,
        "time_limit": data.time_limit,
        "time_mode": data.time_mode,
        "allowed_time": data.allowed_time,
        "zero_overtime": data.zero_overtime,
    }


TIME_INPUT_ROWS = 2  # the most time inputs a time limit uses (start and finish)


class TimeInputForm(forms.Form):
    id = forms.IntegerField(required=False, widget=forms.HiddenInput)
    label = forms.CharField(label=gettext_lazy("Description"), required=False, max_length=255)


def _time_input_forms(i, rows=(), post=None):
    """Description forms of the time limit's inputs (their kinds follow the mode)."""
    if post is not None:
        return [TimeInputForm(post, prefix=f"s{i}-t{k}") for k in range(TIME_INPUT_ROWS)]
    rows = (list(rows) + [te.InputData()] * TIME_INPUT_ROWS)[:TIME_INPUT_ROWS]
    return [
        TimeInputForm(prefix=f"s{i}-t{k}", initial={"id": r.id, "label": r.label})
        for k, r in enumerate(rows)
    ]


def _time_input_data(forms_):
    return [
        te.InputData(f.cleaned_data.get("id"), "aika", f.cleaned_data["label"])
        for f in forms_
        if f.is_valid()
    ]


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
                        prefix=f"s{i}-i{j}",
                        initial={
                            "id": r.id,
                            "kind": r.kind,
                            "label": r.label,
                            "counted": r.counted,
                        },
                    )
                    for j, r in enumerate(rows)
                ],
                "time_inputs": _time_input_forms(i, data.time_inputs),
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
        blocks.append(
            {
                "form": form,
                "inputs": inputs,
                "time_inputs": _time_input_forms(i, post=post),
                "errors": [],
                "name": te.NAMES[i],
            }
        )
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
            f.data_object()
            for f in block["inputs"]
            if f.is_valid() and (f.cleaned_data["label"].strip() or f.cleaned_data.get("id"))
        ]
        data.time_inputs = _time_input_data(block["time_inputs"])
        items.append(data)
    return items, removed


def _render(request, competition, access, series, task, task_form, blocks, **extra):
    checkpoint = extra.get("checkpoint")
    if task is not None and checkpoint is None:
        task.series.competition = competition
        extra.update(task_trials_context(task))
    if checkpoint is not None and checkpoint.pk:
        extra["linked_series"] = checkpoints.linked_tasks(checkpoint).order_by(
            "series__position", "series__pk"
        )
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
            **(instructions_context(competition, task) if task is not None else {}),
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


def _next_number(series):
    """After every task of the series; hidden tasks keep their numbers."""
    return (Task.all_objects.filter(series=series).aggregate(m=Max("number"))["m"] or 0) + 1


def _mapped(prepared, mapping):
    """``prepared`` with the template's input ids replaced by a linked task's."""
    result = []
    for block, old, stored, params, name in prepared:
        inputs = [
            te.InputData(mapping.get(i.id), i.kind, i.label, i.counted) for i in stored.inputs
        ]
        copy = te.Stored(
            stored.kind,
            stored.formula,
            stored.parameters,
            False,
            inputs,
            stored.expected_count,
            stored.drop,
        )
        result.append((block, old, copy, params, name))
    return result


def _checkpoint_previews(competition, checkpoint, fields, prepared):
    """Points in each series following the checkpoint: [{series, rows}]."""
    previews = []
    if checkpoint.pk is None:
        return previews
    for linked in checkpoints.linked_tasks(checkpoint).filter(own_scoring=False, hidden=False):
        mapping = dict(
            InputDefinition.objects.filter(subtask__task=linked).values_list("source", "pk")
        )
        model_task = te.model_task(
            fields | {"number": linked.number},
            [(name, stored, params) for _b, _o, stored, params, name in _mapped(prepared, mapping)],
            task_id=linked.pk,
        )
        model = scoring_model(competition, [linked.series])
        rows = te.preview(model, 0, model_task, replace_id=linked.pk)
        previews.append({"series": linked.series, "rows": rows, "task": linked})
    previews.sort(key=lambda p: (p["series"].position, p["series"].pk))
    return previews


def _move_input(request, blocks, position):
    """Move input row ``j`` of sub-task ``i`` (``"i-j"``) up by one, e.g. to put
    a sheet's 0-point column first. Inputs are named by their order, so the
    moved ones get new names: the formulas must follow (nothing is saved yet)."""
    try:
        i, j = (int(n) for n in position.split("-"))
        inputs = blocks[i]["inputs"]
    except (ValueError, IndexError):
        return
    if not 0 < j < len(inputs):
        return
    inputs[j - 1], inputs[j] = inputs[j], inputs[j - 1]
    if any(f.is_valid() and f.cleaned_data["label"].strip() for f in inputs[j - 1 : j + 1]):
        messages.warning(
            request,
            _(
                "Input moved. Inputs are named a, b, c… in their order, so check the "
                "formulas that use them before saving."
            ),
        )


def _process(request, competition, access, series, task, checkpoint=None):
    post = request.POST
    action = post.get("action", "save")
    if checkpoint is not None:
        task_form = TemplateForm(post, instance=task, checkpoint=checkpoint)
    else:
        task_form = TaskForm(post, instance=task, series=series)
    blocks = _blocks_from_post(post)
    extra_context = {"checkpoint": checkpoint} if checkpoint is not None else {}

    if action.startswith(("add-subtask", "add-inputs-", "move-input-")):
        if action.startswith("move-input-"):
            _move_input(request, blocks, action.removeprefix("move-input-"))
        items, removed = _post_items(blocks)
        extra = {}
        if action == "add-subtask":
            items.append(te.SubTaskData())
        elif action.startswith("add-inputs-"):
            suffix = action.removeprefix("add-inputs-")
            if suffix.isdigit():
                extra[int(suffix)] = 3
        blocks = _blocks_from_data(items, removed, extra)
        return _render(
            request, competition, access, series, task, task_form, blocks, **extra_context
        )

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
        data.inputs = [f.data_object() for f in input_forms]
        data.time_inputs = _time_input_data(block["time_inputs"])
        old = existing.get(data.id)
        if data.id is not None and old is None:
            data.id = None  # not this task's sub-task: treat as new
        try:
            te.check_new_formulas(data, old)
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

    previews = None
    full_formula = ""
    if valid:
        fields = task_form.cleaned_data | {
            "number": task.number if task else (_next_number(series) if series else 0)
        }
        model_task = te.model_task(
            fields,
            [(name, stored, params) for _b, _o, stored, params, name in prepared],
            task_id=task.pk if task else None,
        )
        error = te.formula_error(model_task)
        if error:
            valid = False
            task_form.add_error(None, _("The formula has an error: %(error)s") % {"error": error})
        elif checkpoint is not None:
            full_formula = readable_task_formula(model_task)
            previews = _checkpoint_previews(competition, checkpoint, fields, prepared)
        else:
            model = scoring_model(competition, [series])
            rows = te.preview(model, 0, model_task, replace_id=task.pk if task else None)
            full_formula = readable_task_formula(model_task)
            trial_rows = _trial_preview(series, model_task, task)
            previews = [{"series": None, "rows": rows, "trial_rows": trial_rows, "task": task}]

    lost = 0
    if valid and task is not None:
        keep_subtasks = [old.pk for _b, old, *_ in prepared if old is not None]
        keep_inputs = [i.id for _b, _o, stored, *_ in prepared for i in stored.inputs if i.id]
        if checkpoint is not None:
            lost = checkpoints.values_lost(checkpoint, keep_inputs)
        else:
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
            previews=previews,
            full_formula=full_formula,
            lost=lost,
            **extra_context,
        )

    with transaction.atomic():
        if checkpoint is not None:
            checkpoint.number = task_form.cleaned_data["checkpoint_number"]
            checkpoint.save()
        task = _save(task_form, series, prepared, checkpoint)
        if checkpoint is not None:
            checkpoints.sync_all(checkpoint)
    bump_data_version(competition)
    if checkpoint is not None:
        messages.success(request, _("Task template %(name)s saved.") % {"name": task.name})
        if action == "save-new":
            return redirect("competitions:checkpoint_create", slug=competition.slug)
        return redirect(
            "competitions:checkpoint_edit", slug=competition.slug, checkpoint_pk=checkpoint.pk
        )
    messages.success(request, _("Task %(name)s saved.") % {"name": task.name})
    if action == "save-new":
        return redirect("competitions:task_create", slug=competition.slug, series_pk=series.pk)
    return redirect("competitions:task_edit", slug=competition.slug, task_pk=task.pk)


def _save(task_form, series, prepared, checkpoint=None):
    task = task_form.save(commit=False)
    if task.pk is None:
        if checkpoint is not None:
            task.series, task.checkpoint, task.number = None, checkpoint, None
        else:
            task.series = series
            task.number = _next_number(series)  # after the tasks in use
    task.save()
    kept = []
    for _block, old, stored, params, name in prepared:
        subtask = old or SubTask(task=task)
        subtask.name = name
        subtask.kind = stored.kind
        subtask.formula = stored.formula
        subtask.expected_count = stored.expected_count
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
            definition.counted = item.counted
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
    task_form = TaskForm(initial={"formula": "ss"}, series=series)
    blocks = _blocks_from_data([te.SubTaskData()])
    return _render(request, competition, access, series, None, task_form, blocks)


@competition_view(Perm.EDIT_SETUP)
def task_edit(request, competition, access, task_pk):
    task = get_object_or_404(Task.all_objects, pk=task_pk, series__competition=competition)
    series = task.series
    series.competition = competition
    if task.checkpoint_id and not task.own_scoring:
        return _linked_task(request, competition, access, task)
    if request.method == "POST":
        return _process(request, competition, access, series, task)
    task_form = TaskForm(instance=task, series=series)
    subtasks = task.subtasks.prefetch_related("parameters", "inputs")
    blocks = _blocks_from_data([te.from_subtask(st) for st in subtasks])
    for block, subtask in zip(blocks, subtasks, strict=True):
        block["errors"].extend(te.saved_comma_errors(subtask))
    return _render(request, competition, access, series, task, task_form, blocks)


def _linked_task(request, competition, access, task):
    """A task following its checkpoint: shown, edited on the checkpoint."""
    if request.method == "POST":
        return redirect("competitions:task_edit", slug=competition.slug, task_pk=task.pk)
    task.series.competition = competition
    context = {
        "competition": competition,
        "access": access,
        "series": task.series,
        "task": task,
        "checkpoint": task.checkpoint,
        "subtasks": task.subtasks.prefetch_related("parameters", "inputs"),
        **instructions_context(competition, task),
    }
    context.update(task_trials_context(task))
    return render(request, "competitions/task_linked.html", context)


@competition_view(Perm.EDIT_SETUP)
def task_scoring(request, competition, access, task_pk):
    """Turn a checkpoint task's own scoring on (copy to edit) or off (follow again)."""
    task = get_object_or_404(
        Task.all_objects, pk=task_pk, series__competition=competition, checkpoint__isnull=False
    )
    own = request.POST.get("own") == "1"
    if request.method != "POST" or own == task.own_scoring:
        return redirect("competitions:task_edit", slug=competition.slug, task_pk=task.pk)
    if not own:
        lost = checkpoints.values_lost_on_relink(task)
        if lost and not request.POST.get("confirm_delete"):
            return render(
                request,
                "competitions/setup_delete.html",
                {
                    "competition": competition,
                    "access": access,
                    "object": task,
                    "heading": _("Use the task template's scoring again?"),
                    "warning": _(
                        "This deletes %(count)s entered values of inputs the task template "
                        "does not have."
                    )
                    % {"count": lost},
                    "button": _("Delete the values and use the task template's scoring"),
                    "fields": {"own": "0", "confirm_delete": "1"},
                },
            )
    with transaction.atomic():
        task.own_scoring = own
        task.save(update_fields=["own_scoring"])
        if not own:
            checkpoints.sync(task)
    bump_data_version(competition)
    if own:
        messages.success(request, _("The task now has its own scoring in this series."))
    else:
        messages.success(request, _("The task follows the task template's scoring again."))
    return redirect("competitions:task_edit", slug=competition.slug, task_pk=task.pk)


@competition_view(Perm.EDIT_SETUP)
def task_hidden(request, competition, access, task_pk):
    """Hide a task (kept with its results) or show it again (as the last task)."""
    task = get_object_or_404(Task.all_objects, pk=task_pk, series__competition=competition)
    if request.method == "POST":
        _set_hidden(request, competition, task, request.POST.get("hidden") == "1")
    return redirect("competitions:task_edit", slug=competition.slug, task_pk=task.pk)


def _set_hidden(request, competition, task, hide):
    """Hide the task (kept with its results and number), or take it into use again."""
    task.series.competition = competition
    try:
        checkpoints.set_hidden(task, hide)
    except checkpoints.Conflict as exc:
        messages.error(request, str(exc))
        return
    bump_data_version(competition)
    if task.hidden:
        messages.success(request, _("Task %(name)s hidden.") % {"name": task.name})
    else:
        messages.success(request, _("Task %(name)s is in use again.") % {"name": task.name})


@competition_view(Perm.EDIT_SETUP)
def task_delete(request, competition, access, task_pk):
    task = get_object_or_404(Task.all_objects, pk=task_pk, series__competition=competition)
    if checkpoints.has_results(task):
        # Results are never deleted with a task: it can only be hidden.
        if request.method == "POST":
            _set_hidden(request, competition, task, hide=True)
            return redirect(
                "competitions:series_tasks", slug=competition.slug, series_pk=task.series_id
            )
        return render(
            request,
            "competitions/setup_delete.html",
            {
                "competition": competition,
                "access": access,
                "object": task,
                "heading": _("Hide task %(name)s?") % {"name": task},
                "warning": _(
                    "The task has results, so it can't be deleted. A hidden task is left out "
                    "of results and result entry, and its results are kept. You can take it "
                    "into use again later."
                ),
                "button": _("Hide"),
                "fields": {"hidden": "1"},
            },
        )
    values = InputValue.objects.filter(definition__subtask__task=task).count()
    if request.method == "POST":
        series = task.series
        series.competition = competition
        name = task.name
        # Through arrange, so the later tasks are renumbered and patrols'
        # dropout numbers and the tie-breaks follow their tasks (a gap would
        # shift them by one task).
        remaining = Task.all_objects.filter(series=series).exclude(pk=task.pk)
        try:
            checkpoints.arrange(
                series,
                [
                    ("task", pk)
                    for pk in remaining.order_by("number", "pk").values_list("pk", flat=True)
                ],
            )
        except checkpoints.Conflict as exc:  # e.g. a hidden task with a visible one's name
            messages.error(request, str(exc))
            return redirect("competitions:series_tasks", slug=competition.slug, series_pk=series.pk)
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
    task.number = _next_number(target)
    task.verified = False
    task.hidden = False
    task.legacy_id = None
    task.save()  # a checkpoint's task stays linked to the checkpoint (sources are copied)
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
                InputDefinition(
                    subtask=subtask,
                    name=i.name,
                    kind=i.kind,
                    label=i.label,
                    counted=i.counted,
                    source_id=i.source_id,
                )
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
