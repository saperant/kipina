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
ta          target time: points × the time limit's factor         1–2 times
custom      template and parameters as text (anything else)       any
==========  ====================================================  ==============

Existing sub-tasks are read back into these choices when their stored data
matches what the type would write; otherwise they are shown as *custom*, so
editing never changes a formula the user didn't touch. Saving keeps the
original template of a standard sub-task (old Kipa had three equivalent-ish
versions) and parameters the editor doesn't manage.

Every type except *custom* can also have a **time limit** (aikaraja, see
:data:`TIME_LIMIT`): the sub-task's points shrink linearly from full points
at the allowed time to zero at the given overtime. *Target time* (``ta``)
is the time limit alone: its points are the given points times the time
limit's factor. The time inputs come after the sub-task's own inputs.

Every type also has the count check (``competitions.count_check``): inputs
marked as count columns and the expected total count. It never changes the
formula or the points, so an input only for the check (the 0-point column
of a sheet) is simply an input no formula uses.
"""

import re
import string
from dataclasses import dataclass, field
from decimal import Decimal, InvalidOperation
from types import SimpleNamespace

from django.utils.translation import gettext as _
from django.utils.translation import gettext_lazy

from scoring import model as sm
from scoring.calculate import calculate_series
from scoring.evaluator import compile_formula
from scoring.legacy_formula import FORMULA_PARAMETERS, task_formula
from scoring.parser import stray_comma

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
    ("ta", gettext_lazy("Target time → points")),
    ("custom", gettext_lazy("Template and parameters (advanced)")),
]
STANDARD_KINDS = ("rp", "ka", "ala", "vk")
FIXED_INPUTS = {"kp": ["piste"], "rp": ["piste"], "ka": ["aika"], "ala": ["aika", "aika"]}
#: Number inputs ("piste" above may also be a whole number).
NUMBER_KINDS = ("piste", "kokonais")
PERFORMANCE = {"rp": "a", "ka": "a", "ala": "aikavali(a,b)"}
NAMES = string.ascii_lowercase + string.ascii_uppercase

# The time limit: ``(points)`` + TIME_LIMIT. Multiplying before dividing
# keeps exact halves exact in both rule profiles (see docs/scoring.md, R8).
# overtime = time - allowed, clamped to [0, zero]; points × (zero - overtime) / zero.
TIME_LIMIT = (
    "*(aikaraja_nolla-min([aikaraja_nolla,max([0,aikaraja_aika-aikaraja_raja])]))/aikaraja_nolla"
)
TIME_LIMIT_PARAMETERS = ("aikaraja_aika", "aikaraja_raja", "aikaraja_nolla")
#: How the time is entered: input kinds, and the time from their names.
TIME_MODES = {
    "duration": (["aika"], lambda a: a),
    "start_end": (["aika", "aika"], lambda a, b: f"aikavali({a},{b})"),
    "overtime": (["mmss"], lambda a: a),
}
TIME_MODE_CHOICES = [
    ("duration", gettext_lazy("performance time (h:mm:ss)")),
    ("start_end", gettext_lazy("start and finish time")),
    ("overtime", gettext_lazy("overtime directly (mm:ss)")),
]
TARGET = "jaettavat"  # the target time type's points before the time limit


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
    time_limit: bool = False  # TIME_LIMIT (always on for ta)
    time_mode: str = "duration"  # TIME_MODES
    allowed_time: str = ""  # h:mm:ss; not used with overtime
    zero_overtime: str = ""  # mm:ss
    time_inputs: list = field(default_factory=list)  # [InputData]


# --------------------------------------------------------------------------
# Reading stored sub-tasks


def _fixed_kinds(kinds):
    """Input kinds as FIXED_INPUTS names them: a whole number is a number."""
    return ["piste" if k in NUMBER_KINDS else k for k in kinds]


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
    params = [(p.name, p.value) for p in subtask.parameters.all()]
    inputs = [InputData(i.pk, i.kind, i.label, i.counted) for i in subtask.inputs.all()]
    stored = SimpleNamespace(
        pk=subtask.pk, kind=subtask.kind, formula=subtask.formula, params=params, inputs=inputs
    )
    data = _with_time_limit(stored) or _from_parts(stored)
    data.expected_count = subtask.expected_count
    return data


def _with_time_limit(stored):
    """Editor data of a sub-task with a time limit, or None if it has none."""
    formula = _compact(stored.formula)
    by_name = dict(stored.params)
    suffix = ")" + TIME_LIMIT
    if (
        not formula.startswith("(")
        or not formula.endswith(suffix)
        or len(by_name) != len(stored.params)
        or any(name not in by_name for name in TIME_LIMIT_PARAMETERS)
    ):
        return None
    base = formula[1 : -len(suffix)]
    time = _compact(by_name["aikaraja_aika"])
    for mode, (kinds, make) in TIME_MODES.items():
        count = len(kinds)
        if len(stored.inputs) < count:
            continue
        own, timed = stored.inputs[:-count], stored.inputs[-count:]
        names = NAMES[len(own) : len(own) + count]
        if [i.kind for i in timed] != kinds or time != make(*names):
            continue
        rest = [(n, v) for n, v in stored.params if n not in TIME_LIMIT_PARAMETERS]
        if base == TARGET and not own and stored.kind == "ka" and TARGET in by_name:
            data = SubTaskData(
                id=stored.pk, kind="ta", points=entry.display("piste", by_name[TARGET])
            )
        else:
            data = _from_parts(
                SimpleNamespace(
                    pk=stored.pk, kind=stored.kind, formula=base, params=rest, inputs=own
                )
            )
            if data.kind == "custom":
                return None  # the whole sub-task is shown as custom
        data.time_limit = True
        data.time_mode = mode
        data.time_inputs = timed
        allowed = by_name["aikaraja_raja"].strip()
        data.allowed_time = "" if mode == "overtime" else entry.display("aika", allowed)
        data.zero_overtime = entry.display("mmss", by_name["aikaraja_nolla"].strip())
        try:
            again = to_stored(data, SimpleNamespace(kind=stored.kind, formula=stored.formula))
        except Invalid:
            return None
        if _compact(again.formula) != formula or any(
            not _same(by_name.get(name, "").strip(), value)
            and not (name == "oikea" and _is_zero(by_name.get(name, "")) and _is_zero(value))
            for name, value in again.parameters
        ):
            return None
        return data
    return None


def _from_parts(subtask):
    params = subtask.params
    inputs = subtask.inputs
    by_name = dict(params)
    kinds = _fixed_kinds(i.kind for i in inputs)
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
        stored = _to_stored(data, subtask)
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


def check_commas(text, what):
    """Refuse a comma outside a call's or a list's brackets (``a*0,25``).

    The decimal separator in formulas is a point; see
    :func:`scoring.parser.stray_comma` for why such a comma is never meant.
    """
    if stray_comma(text) is not None:
        raise Invalid(
            _(
                "%(what)s: a comma outside a function's brackets. Write decimals with a "
                "point (0.25, not 0,25); a comma only separates a function's arguments."
            )
            % {"what": what}
        )


def saved_comma_errors(subtask):
    """Messages for a stored sub-task's formulas with a stray comma (shown on opening)."""
    errors = []
    for parameter in subtask.parameters.all():
        if parameter.name in FORMULA_PARAMETERS:
            try:
                check_commas(parameter.value, _("Formula"))
            except Invalid as exc:
                errors.append(str(exc))
    return errors


def check_new_formulas(data, existing):
    """:func:`check_commas` for the formulas typed in a sub-task's editor.

    A formula that is saved already (``existing``, the stored sub-task) is
    not checked, so an imported competition can still be edited.
    """
    saved = set()
    if existing is not None:
        saved = {p.value.strip() for p in existing.parameters.all()}
    fields = []
    if data.kind == "pk":
        fields.append((data.formula, _("Points formula")))
    elif data.kind == "vk":
        fields.append((data.formula, _("Performance formula")))
        if data.best_mode == "fixed":
            fields.append((data.best_value, _("Full points performance")))
        if data.zero_mode == "fixed":
            fields.append((data.zero_value, _("Zero points performance")))
    for text, what in fields:
        text = (text or "").strip()
        if text not in saved:
            check_commas(text, what)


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
    drop: tuple = ()  # parameter names to remove (a time limit turned off)


def to_stored(data, existing=None):
    """Turn editor data into stored form. ``existing``: the stored sub-task."""
    if data.kind == "ta" or (data.time_limit and data.kind != "custom"):
        stored = _with_limit(data, existing)
    else:
        stored = _to_stored(data, existing)
        if data.kind != "custom":
            stored.drop = TIME_LIMIT_PARAMETERS
    stored.expected_count = data.expected_count or None
    counted = [i for i in stored.inputs if i.counted]
    if any(i.kind not in NUMBER_KINDS for i in counted):
        raise Invalid(_("A count column must be a number input."))
    if stored.expected_count and not counted:
        raise Invalid(_("Mark the inputs whose counts add up to the expected total."))
    return stored


def _overtime_seconds(text, what):
    try:
        value = entry.parse("mmss", text)
    except entry.InvalidValue as exc:
        raise Invalid(f"{what}: {exc}") from None
    if value is None:
        raise Invalid(_("%(what)s is required.") % {"what": what})
    if value in entry.MARKERS or Decimal(value) <= 0:
        raise Invalid(_("%(what)s: enter a time longer than zero.") % {"what": what})
    return value


def _with_limit(data, existing):
    """Stored form of a sub-task with a time limit (and of target time)."""
    kinds, make = TIME_MODES.get(data.time_mode, TIME_MODES["duration"])
    zero = _overtime_seconds(data.zero_overtime, _("Overtime that gives zero points"))
    if data.time_mode == "overtime":
        allowed = "0"
    else:
        try:
            allowed = entry.parse("aika", data.allowed_time)
        except entry.InvalidValue as exc:
            raise Invalid(f"{_('Allowed time')}: {exc}") from None
        if allowed is None or allowed in entry.MARKERS:
            raise Invalid(_("%(what)s is required.") % {"what": _("Allowed time")})
    base_existing = None
    if existing is not None:
        formula = _compact(existing.formula)
        suffix = ")" + TIME_LIMIT
        if formula.startswith("(") and formula.endswith(suffix):
            formula = formula[1 : -len(suffix)]
        base_existing = SimpleNamespace(kind=existing.kind, formula=formula)
    if data.kind == "ta":
        base = Stored("ka", TARGET, [(TARGET, _number(data.points, _("Points")))], False, [])
    else:
        base = _to_stored(data, base_existing)
    timed = (list(data.time_inputs) + [InputData() for _ in kinds])[: len(kinds)]
    defaults = {
        "duration": [_("Performance time")],
        "start_end": [_("Start time"), _("Finish time")],
        "overtime": [_("Overtime")],
    }[data.time_mode if data.time_mode in TIME_MODES else "duration"]
    timed = [
        InputData(i.id, kind, i.label.strip() or default, False)
        for i, kind, default in zip(timed, kinds, defaults, strict=True)
    ]
    inputs = base.inputs + timed
    if len(inputs) > len(NAMES):
        raise Invalid(_("Too many inputs."))
    names = NAMES[len(base.inputs) : len(inputs)]
    params = list(base.parameters) + [
        ("aikaraja_aika", make(*names)),
        ("aikaraja_raja", allowed),
        ("aikaraja_nolla", zero),
    ]
    formula = "(" + _compact(base.formula) + ")" + TIME_LIMIT
    return Stored(base.kind, formula, params, False, inputs)


def _to_stored(data, existing):
    kind = data.kind
    if kind in FIXED_INPUTS:
        wanted = FIXED_INPUTS[kind]
        inputs = (list(data.inputs) + [InputData() for _ in wanted])[: len(wanted)]
        inputs = [
            InputData(
                i.id,
                i.kind if k == "piste" and i.kind in NUMBER_KINDS else k,
                i.label.strip(),
                i.counted,
            )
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
        if _compact(formula) not in ("a", "ss") or data.time_limit:
            formula = "a"  # with a time limit, "ss" would add up the times too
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
        performance = data.formula.strip()
        if not performance and len(inputs) == 1:
            performance = "a"  # one input: it is the performance as such
        if not performance:
            raise Invalid(_("Write the performance formula."))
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
        if name in stored.drop and name not in managed:
            continue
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
