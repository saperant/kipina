"""The task editor: sub-task types ↔ stored formula templates and parameters.

The engine only sees a sub-task's formula template and its parameters (see
docs/scoring.md). Like old Kipa, the editor offers a few *types* and
generates the template and parameters from simple choices:

==========  ====================================================  ==============
type        meaning                                               inputs
==========  ====================================================  ==============
kp          points entered directly                               1 number
rp          raw result → points (best/zero point interpolation)   1 number
ka          total time → points                                   1 time
ala         start and end time → points                           2 times
vk          own formula for the performance → points              any
pk          own formula for the points                            any
custom      template and parameters as text (anything else)       any
==========  ====================================================  ==============

Existing sub-tasks are read back into these choices when their stored data
matches what the type would write; otherwise they are shown as *custom*, so
editing never changes a formula the user didn't touch. Saving keeps the
original template of a standard sub-task (old Kipa had three equivalent-ish
versions) and parameters the editor doesn't manage.

Every type also has the count check (``competitions.count_check``): inputs
marked as count columns and the expected total count. It never changes the
formula or the points, so an input only for the check (the 0-point column
of a sheet) is simply an input no formula uses.
"""

import re
import string
from dataclasses import dataclass, field
from decimal import Decimal, InvalidOperation

from django.utils.translation import gettext as _
from django.utils.translation import gettext_lazy

from scoring import model as sm
from scoring.calculate import calculate_series
from scoring.evaluator import compile_formula
from scoring.legacy_formula import task_formula

from . import entry

STANDARD_TEMPLATE = (
    "max(interpoloi(parhaan_haku([arvio(vartion_kaava-oikea),"
    "nollan_kerroin*tapa(arvio(nollan_kaava-oikea))]),"
    "parhaan_haku(arvio(parhaan_kaava-oikea)),jaettavat,"
    "nollan_kerroin*tapa(arvio(nollan_kaava-oikea))))"
)
# Older versions of the same template, still found in old competitions.
OLDER_TEMPLATES = (
    "interpoloi(arvio(vartion_kaava-oikea),parhaan_haku(arvio(parhaan_kaava-oikea)),"
    "jaettavat,nollan_kerroin*tapa(arvio(nollan_kaava-oikea)))",
    "interpoloi(parhaan_haku(arvio(vartion_kaava-oikea),"
    "nollan_kerroin*tapa(arvio(nollan_kaava-oikea))),"
    "parhaan_haku(arvio(parhaan_kaava-oikea)),jaettavat,"
    "nollan_kerroin*tapa(arvio(nollan_kaava-oikea)))",
)
STANDARD_PARAMETERS = (  # in the order old Kipa created them
    "parhaan_kaava",
    "oikea",
    "jaettavat",
    "nollan_kaava",
    "parhaan_haku",
    "vartion_kaava",
    "tapa",
    "arvio",
    "nollan_kerroin",
)
ALL = "suor*muk"

KINDS = [
    ("kp", gettext_lazy("Points entered directly")),
    ("rp", gettext_lazy("Raw points → points")),
    ("ka", gettext_lazy("Time → points")),
    ("ala", gettext_lazy("Start and end time → points")),
    ("vk", gettext_lazy("Own performance formula → points")),
    ("pk", gettext_lazy("Own points formula")),
    ("custom", gettext_lazy("Template and parameters (advanced)")),
]
STANDARD_KINDS = ("rp", "ka", "ala", "vk")
FIXED_INPUTS = {"kp": ["piste"], "rp": ["piste"], "ka": ["aika"], "ala": ["aika", "aika"]}
PERFORMANCE = {"rp": "a", "ka": "a", "ala": "aikavali(a,b)"}
NAMES = string.ascii_lowercase + string.ascii_uppercase


def _compact(text):
    return re.sub(r"\s+", "", text or "")


def is_standard_template(text):
    return _compact(text) in (STANDARD_TEMPLATE, *OLDER_TEMPLATES)


@dataclass
class InputData:
    id: int | None = None
    kind: str = "piste"
    label: str = ""
    counted: bool = False  # a count column (count_check)


@dataclass
class SubTaskData:
    id: int | None = None
    kind: str = "kp"
    inputs: list = field(default_factory=list)
    formula: str = ""  # vk: performance, pk: points, custom: template
    parameters: str = ""  # custom only: "name = value" lines
    best_mode: str = "max"  # min / max / fixed
    best_value: str = ""
    points: str = ""
    zero_mode: str = "median"  # median / fixed
    zero_factor: str = "1.5"
    zero_value: str = ""
    estimate: bool = False
    correct: str = ""
    expected_count: int | None = None  # count_check: the count columns' total


# --------------------------------------------------------------------------
# Reading stored sub-tasks


def _is_time_kind(kind):
    return kind in ("ka", "ala")


def _show_value(kind, value):
    """A stored parameter value as the user types it."""
    if _is_time_kind(kind):
        return entry.display("aika", value)
    if kind == "rp":
        return entry.display("piste", value)
    return value


def _custom(subtask, params, inputs):
    return SubTaskData(
        id=subtask.pk,
        kind="custom",
        inputs=inputs,
        formula=subtask.formula,
        parameters="\n".join(f"{name} = {value}" for name, value in params),
    )


def from_subtask(subtask):
    """Editor data for a stored sub-task (custom if it fits no type)."""
    data = _from_subtask(subtask)
    data.expected_count = subtask.expected_count
    return data


def _from_subtask(subtask):
    params = [(p.name, p.value) for p in subtask.parameters.all()]
    inputs = [InputData(i.pk, i.kind, i.label, i.counted) for i in subtask.inputs.all()]
    by_name = dict(params)
    kinds = [i.kind for i in inputs]
    duplicate_names = len(by_name) != len(params)
    formula = _compact(subtask.formula)

    if subtask.kind == "kp" and kinds == ["piste"] and formula in ("a", "ss"):
        # Saving keeps the formula and any (unused) parameters as they are.
        return SubTaskData(id=subtask.pk, kind="kp", inputs=inputs)
    if (
        subtask.kind == "pk"
        and formula == "vartion_kaava"
        and not duplicate_names
        and "vartion_kaava" in by_name
    ):
        return SubTaskData(
            id=subtask.pk, kind="pk", inputs=inputs, formula=by_name["vartion_kaava"]
        )
    if (
        subtask.kind not in STANDARD_KINDS
        or duplicate_names
        or not is_standard_template(subtask.formula)
        or any(name not in by_name for name in STANDARD_PARAMETERS)
    ):
        return _custom(subtask, params, inputs)

    kind = subtask.kind
    p = {name: by_name[name].strip() for name in STANDARD_PARAMETERS}
    if kind in FIXED_INPUTS and kinds != FIXED_INPUTS[kind]:
        return _custom(subtask, params, inputs)
    if kind in PERFORMANCE and _compact(p["vartion_kaava"]) != PERFORMANCE[kind]:
        return _custom(subtask, params, inputs)
    data = SubTaskData(
        id=subtask.pk, kind=kind, inputs=inputs, points=entry.display("piste", p["jaettavat"])
    )
    if kind == "vk":
        data.formula = p["vartion_kaava"]

    if p["parhaan_haku"] in ("min", "max") and _compact(p["parhaan_kaava"]) == ALL:
        data.best_mode = p["parhaan_haku"]
    elif p["parhaan_haku"] == "":
        data.best_mode = "fixed"
        data.best_value = _show_value(kind, p["parhaan_kaava"])
    else:
        return _custom(subtask, params, inputs)

    if p["tapa"] == "med" and _compact(p["nollan_kaava"]) == ALL:
        data.zero_mode = "median"
        data.zero_factor = p["nollan_kerroin"]
    elif p["tapa"] == "" and _is_one(p["nollan_kerroin"]):
        data.zero_mode = "fixed"
        data.zero_value = _show_value(kind, p["nollan_kaava"])
        data.zero_factor = ""
    else:
        return _custom(subtask, params, inputs)

    if p["arvio"] == "abs":
        data.estimate = True
        data.correct = _show_value(kind, p["oikea"])
    elif p["arvio"] == "" and _is_zero(p["oikea"]):
        data.estimate = False
    else:
        return _custom(subtask, params, inputs)
    if kind == "ala" and data.estimate:
        return _custom(subtask, params, inputs)
    if not _round_trips(data, subtask, by_name):
        return _custom(subtask, params, inputs)
    return data


def _same(a, b):
    if _compact(a) == _compact(b):
        return True
    x, y = _decimal(a), _decimal(b)
    return x is not None and x == y


def _round_trips(data, subtask, by_name):
    """Would saving ``data`` unchanged store the same parameter values?"""
    try:
        stored = to_stored(data, subtask)
    except Invalid:
        return False
    for name, value in stored.parameters:
        old = by_name.get(name, "")
        if name == "oikea" and _is_zero(old) and _is_zero(value):
            continue
        if not _same(old.strip(), value):
            return False
    return True


def _decimal(text):
    try:
        return Decimal(text)
    except (InvalidOperation, TypeError):
        return None


def _is_one(text):
    return _decimal(text) == 1


def _is_zero(text):
    return text == "" or _decimal(text) == 0


# --------------------------------------------------------------------------
# Writing


class Invalid(ValueError):
    pass


def _number(text, what):
    try:
        value = entry.parse("piste", text)
    except entry.InvalidValue:
        value = None
    if value is None or value in entry.MARKERS:
        raise Invalid(_("%(what)s: enter a number.") % {"what": what})
    return value


def _value(kind, text, what):
    """A best/zero/correct value: number, time or formula depending on the type."""
    text = (text or "").strip()
    if not text:
        raise Invalid(_("%(what)s is required.") % {"what": what})
    if _is_time_kind(kind):
        try:
            value = entry.parse("aika", text)
        except entry.InvalidValue as exc:
            raise Invalid(f"{what}: {exc}") from None
        if value in entry.MARKERS:
            raise Invalid(_("%(what)s: enter a time.") % {"what": what})
        return value
    if kind == "rp":
        return _number(text, what)
    return text  # vk: a formula


def parse_parameters(text):
    """``name = value`` lines → [(name, value)]."""
    result = []
    for number, line in enumerate((text or "").splitlines(), 1):
        if not line.strip():
            continue
        name, sep, value = line.partition("=")
        name = name.strip()
        if not sep or not re.fullmatch(r"[^\W\d]\w*", name):
            raise Invalid(_("Parameters, line %(line)s: write name = value.") % {"line": number})
        if name in dict(result):
            raise Invalid(_("Parameter %(name)s is given twice.") % {"name": name})
        result.append((name, value.strip()))
    return result


@dataclass
class Stored:
    """What a sub-task looks like in the database."""

    kind: str
    formula: str
    parameters: list  # [(name, value)]: the managed ones; see replace_parameters
    replace_parameters: bool  # True: exactly these; False: upsert, keep others
    inputs: list  # [InputData] with kinds fixed
    expected_count: int | None = None  # count_check


def to_stored(data, existing=None):
    """Turn editor data into stored form. ``existing``: the stored sub-task."""
    stored = _to_stored(data, existing)
    stored.expected_count = data.expected_count or None
    counted = [i for i in stored.inputs if i.counted]
    if any(i.kind != "piste" for i in counted):
        raise Invalid(_("A count column must be a number input."))
    if stored.expected_count and not counted:
        raise Invalid(_("Mark the inputs whose counts add up to the expected total."))
    return stored


def _to_stored(data, existing):
    kind = data.kind
    if kind in FIXED_INPUTS:
        wanted = FIXED_INPUTS[kind]
        inputs = (list(data.inputs) + [InputData() for _ in wanted])[: len(wanted)]
        inputs = [
            InputData(i.id, k, i.label.strip(), i.counted)
            for i, k in zip(inputs, wanted, strict=True)
        ]
    else:
        inputs = [i for i in data.inputs if i.label.strip()]
        if not inputs and kind != "custom":
            raise Invalid(_("Add at least one input (give it a description)."))
    if len(inputs) > len(NAMES):
        raise Invalid(_("Too many inputs."))

    if kind == "kp":
        formula = existing.formula if existing and existing.kind == "kp" else "a"
        if _compact(formula) not in ("a", "ss"):
            formula = "a"
        return Stored("kp", formula, [], False, inputs)
    if kind == "pk":
        if not data.formula.strip():
            raise Invalid(_("Write the points formula."))
        return Stored(
            "pk", "vartion_kaava", [("vartion_kaava", data.formula.strip())], False, inputs
        )
    if kind == "custom":
        if not data.formula.strip():
            raise Invalid(_("Write the formula template."))
        stored_kind = existing.kind if existing and existing.kind else "vk"
        return Stored(
            stored_kind, data.formula.strip(), parse_parameters(data.parameters), True, inputs
        )

    # Standard types
    template = STANDARD_TEMPLATE
    if existing is not None and is_standard_template(existing.formula):
        template = existing.formula  # keep the version the results were made with
    if kind == "vk":
        if not data.formula.strip():
            raise Invalid(_("Write the performance formula."))
        performance = data.formula.strip()
    else:
        performance = PERFORMANCE[kind]
    params = {
        "parhaan_kaava": ALL,
        "oikea": "0",
        "jaettavat": _number(data.points, _("Points")),
        "nollan_kaava": ALL,
        "parhaan_haku": "",
        "vartion_kaava": performance,
        "tapa": "med",
        "arvio": "",
        "nollan_kerroin": "1",
    }
    if data.best_mode in ("min", "max"):
        params["parhaan_haku"] = data.best_mode
    else:
        params["parhaan_kaava"] = _value(kind, data.best_value, _("Full points performance"))
    if data.zero_mode == "median":
        params["nollan_kerroin"] = _number(
            data.zero_factor, _("Factor of the middle result (median)")
        )
    else:
        params["tapa"] = ""
        params["nollan_kaava"] = _value(kind, data.zero_value, _("Zero points performance"))
    if data.estimate and kind != "ala":
        params["arvio"] = "abs"
        params["oikea"] = _value(kind, data.correct, _("Correct answer"))
    return Stored(kind, template, list(params.items()), False, inputs)


def merged_parameters(stored, existing_parameters):
    """The parameter list to store: [(name, value)] in order."""
    if stored.replace_parameters:
        return list(stored.parameters)
    managed = dict(stored.parameters)
    result = []
    for name, value in existing_parameters:
        new = managed.pop(name, value)
        result.append((name, value if _compact(new) == _compact(value) else new))
    result.extend(managed.items())
    return result


# --------------------------------------------------------------------------
# Checking and previewing with the scoring engine


def model_task(task_fields, subtasks, task_id=None):
    """A scoring-engine task from editor data.

    ``subtasks``: [(name, Stored, parameters)] where parameters are the final
    list to store.
    """
    task = sm.Task(
        id=task_id if task_id is not None else -1,
        name=task_fields["name"],
        number=task_fields["number"],
        formula=task_fields["formula"],
        short_name=task_fields.get("short_name", ""),
        max_points=task_fields.get("max_points", ""),
        verified=True,
    )
    fake_id = -1
    for name, stored, parameters in subtasks:
        inputs = []
        for index, data in enumerate(stored.inputs):
            input_id = data.id
            if input_id is None:
                fake_id -= 1
                input_id = fake_id
            inputs.append(sm.InputDef(id=input_id, name=NAMES[index], type=data.kind))
        task.subtasks.append(
            sm.SubTask(
                id=-1,
                name=name,
                type=stored.kind,
                formula=stored.formula,
                parameters=parameters,
                inputs=inputs,
            )
        )
    return task


def formula_error(task):
    """The syntax error of the task's complete formula, or None."""
    compiled = compile_formula(task_formula(task))
    return compiled.error


def preview(model, series_index, task, replace_id=None):
    """Points per patrol with ``task`` in place of the task ``replace_id``.

    Returns [(patrol, current, new)] where current is None for a new task.
    Both calculations treat the task as checked. A hidden task (not in the
    model) has no preview.
    """
    series = model.series[series_index]
    current = {}
    if replace_id is not None and all(t.id != replace_id for t in series.tasks):
        return []  # a hidden task: not calculated, so nothing to preview
    if replace_id is not None:
        for t in series.tasks:
            if t.id == replace_id:
                t.verified = True
        index = [t.id for t in series.tasks].index(replace_id)
        result = calculate_series(model, series)
        current = {row.patrol.id: row.cells[index] for row in result.rows}
        task.number = series.tasks[index].number  # the engine's number (see close_gaps)
        series.tasks[index] = task
    else:
        task.number = max([t.number for t in series.tasks] + [0]) + 1
        series.tasks.append(task)
    series.tasks.sort(key=lambda t: (t.number, t.id))
    index = series.tasks.index(task)
    result = calculate_series(model, series)
    rows = [(row.patrol, current.get(row.patrol.id), row.cells[index]) for row in result.rows]
    rows.sort(key=lambda r: r[0].number)
    return rows
