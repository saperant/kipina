"""Assemble a task's full formula from its stored parts, as legacy Kipa did.

Old competitions store formulas as templates plus text parameters
(``jaettavat``, ``vartion_kaava``, …) and relative variable names (``a``,
``.a``, ``..b.a``). Legacy Kipa combined them with text substitution; the
rules are documented in legacy/kipa-spec/02 §2.3 and have quirks that real
data depends on, so they are ported here faithfully.

The difference to legacy: the formula is built once per task with
:data:`~scoring.evaluator.PATROL` in place of the patrol number, not once per
patrol.
"""

import re

from .evaluator import PATROL
from .parser import stray_comma


def make_absolute(expression, stack, patrol):
    """Rewrite relative names to absolute paths (legacy ``korvaa``).

    ``a`` → ``task.sub.a.<patrol>``, ``.a`` → ``task.sub.a``,
    ``..b.a`` → ``task.b.a``, ``...t.c.a`` → ``t.c.a``.
    """
    # First remove every "x.." (legacy quirk).
    while re.search(r"([^-.+*/(),]+[.][.])", expression):
        expression = re.sub(r"([^-.+*/()]+[.][.])", "", expression, count=1)
    matches = re.finditer(
        r"(?<!])(\.{0,3})([^\W\d_]\w*)(?:\.(\w+))?(?:\.(\w+))?(?:\.(\w+))?(?!\w*[(])",
        expression,
    )
    changes = []
    for match in matches:
        groups = match.groups()
        new = ""
        up = len(groups[0])
        if patrol:
            if up > 0:
                up = up - 1
            for i in range(len(stack) - up):
                new = new + "." + stack[i]
            for g in groups[1:]:
                if g:
                    new = new + "." + g
            if len(groups[0]) == 0:
                new = new + "." + patrol
            new = new[1:]
            changes.append((match.start(), match.end(), new))
    if not changes:
        return expression
    result = expression[: changes[0][0]]
    for i in range(len(changes) - 1):
        result = result + changes[i][2]
        result = result + expression[changes[i][1] : changes[i + 1][0]]
    result = result + changes[-1][2]
    return result + expression[changes[-1][1] :]


def as_set(expression):
    """Turn a per-patrol expression into one over all patrols (legacy ``suoritusJoukko``).

    ``a*b`` → ``.a*.b``. Note: legacy passes ``re.UNICODE`` as the *count*
    argument of ``re.sub`` (32 replacements at most); kept for fidelity.
    """
    result = re.sub(
        r"(([.][^-,+*/ ]+)+)(\.[^-,+*/)(]*)(?![^-,+*/() ])", r"\g<1>", expression, count=32
    )
    return re.sub(r"(?<![^\W\d_])(?<!\.)([^\W\d_]\w*)(?!\w*[(.])", r".\g<1>", result, count=32)


MAX_SUBSTITUTION_ROUNDS = 50
# Parameters that refer to each other twice (p0 = p1+p1, p1 = p2+p2, …) double
# the formula at every step: without a limit, a few dozen of them fill the
# server's memory. Real formulas stay far below this.
MAX_FORMULA_LENGTH = 20_000


class _TooLong(Exception):
    pass


def _sub(name, value, text):
    text = re.sub(name + r"(?!\w+)", value, text)
    if len(text) > MAX_FORMULA_LENGTH:
        raise _TooLong
    return text


def substitute_parameters(formula, parameters):
    """Substitute parameters, ``muk`` and ``suor`` until nothing changes (legacy).

    A formula that grows too long gives a syntax error (an error cell)."""
    try:
        return _substitute(formula, dict(parameters))
    except _TooLong:
        return "parametrit_tuottavat_liian_pitkan_kaavan("


def _substitute(formula, params):
    changed = True
    rounds = 0
    while changed:
        rounds += 1
        if rounds > MAX_SUBSTITUTION_ROUNDS:
            # A parameter refers to itself. Legacy Kipa hung here.
            return "(" + formula + ")+parametrisilmukka("

        old = formula
        for name, value in params.items():
            formula = _sub(name, value, formula)
        formula = _sub("muk", "..mukana", formula)
        if "vartion_kaava" in params:
            performance = params["vartion_kaava"]
            for name, value in params.items():
                performance = _sub(name, value, performance)
            formula = _sub("suor", as_set(performance), formula)
        changed = formula != old
    return formula


def subtask_formula(task, subtask, patrol=PATROL):
    stack = [task.key, subtask.name]
    formula = subtask.formula
    if formula == "ss" and subtask.inputs:
        formula = "+".join(i.name for i in subtask.inputs)
    formula = substitute_parameters(formula, subtask.parameters)
    formula = make_absolute(formula, stack, patrol)
    return re.sub("vartio" + r"(?!\w+)", patrol, formula)


def task_formula(task, patrol=PATROL):
    """The task's complete formula (legacy ``luoTehtavanKaava``)."""
    parts = [(st.name, subtask_formula(task, st, patrol)) for st in task.subtasks]
    if task.formula.lower() == "ss" and parts:
        formula = "+".join("max([0," + f + "])" for _, f in parts)
    else:
        formula = task.formula.lower()
        for name, part in parts:
            formula = re.sub(
                r"(?<!\w|[.])" + name + r"(?<![.])(?!\w+)(?![.])",
                "max([0," + part + "])",
                formula,
            )
    return formula.lower()


def readable_task_formula(task):
    """The task's complete formula written for people (the "avattu kaava").

    The same expression as :func:`task_formula` (the task's formula with each
    sub-task's formula put in place of its name, parameters substituted), but
    names are shown relative to the task: ``b.a`` is input ``a`` of sub-task
    ``b`` for the patrol being calculated, ``.b.a`` the same input of every
    patrol (a set, as in ``med(.b.a)``); with a single sub-task its name is
    left out (``a``, ``.a``). ``x-0`` from an empty correct answer is dropped,
    and the terms of a sum go on lines of their own.
    """
    formula = task_formula(task)
    prefix = task.key.lower() + "."
    single = len(task.subtasks) == 1
    sub_prefix = task.subtasks[0].name.lower() + "." if single else None

    def relative(match):
        name = match.group(0)[len(prefix) :]
        per_patrol = name.endswith("." + PATROL)
        if per_patrol:
            name = name[: -len(PATROL) - 1]
        if single and name.startswith(sub_prefix):
            name = name[len(sub_prefix) :]
        return name if per_patrol else "." + name

    formula = re.sub(r"(?<![\w.])" + re.escape(prefix) + r"\w+(?:\.\w+)*", relative, formula)
    formula = re.sub(r"(?<![\w.])" + PATROL + r"(?!\w)", "vartio", formula)
    formula = re.sub(r"(?<=[\w)\]])-0(?=[),\]]|$)", "", formula)
    return _break_sum(formula)


def _break_sum(formula):
    """Put each top-level term of a sum on a line of its own."""
    depth = 0
    out = []
    previous = ""
    for ch in formula:
        if ch in "([":
            depth += 1
        elif ch in ")]":
            depth -= 1
        elif depth == 0 and ch in "+-" and previous and (previous.isalnum() or previous in "_)]"):
            out.append("\n")
        out.append(ch)
        previous = ch
    return "".join(out)


#: Parameters that hold a formula people write (performance, best, zero).
#: Other parameters are template fragments, where a comma may be meant.
FORMULA_PARAMETERS = ("vartion_kaava", "parhaan_kaava", "nollan_kaava")


def stray_commas(task):
    """``[(part, text)]``: formulas of the task with a comma that is never meant.

    Checked are the task's own formula (``part`` None) and the formula
    parameters of its sub-tasks (``part`` is "a: vartion_kaava" etc.), each
    on its own as written: a template may itself build a tuple on purpose
    (older Kipa templates with an empty ``parhaan_haku``). See
    :func:`scoring.parser.stray_comma`.
    """
    found = []
    if task.formula.lower() != "ss" and stray_comma(task.formula) is not None:
        found.append((None, task.formula))
    for subtask in task.subtasks:
        for name, value in subtask.parameters:
            if name in FORMULA_PARAMETERS and stray_comma(value) is not None:
                found.append((f"{subtask.name}: {name}", value))
    return found
