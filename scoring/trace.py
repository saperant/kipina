"""Calculation trace: how one patrol's points for one task come about.

Old Kipa logged the calculation as HTML into global state. Here the trace is
structured: the formulas at each stage (template, parameters substituted,
complete formula) and every function call with its arguments and result,
in evaluation order with nesting depth. The final cell after post-processing
(rounding, H/E/S/K, jury decision, max-points flag) comes from the normal
series calculation, so the trace always agrees with the results.
"""

from dataclasses import dataclass, field
from decimal import Decimal

from .calculate import _Inputs, calculate_series, variable_tree
from .evaluator import Evaluation, compile_formula
from .legacy_formula import stray_commas, subtask_formula, task_formula
from .parser import Call, Const, Name, Subscript
from .runtime import FUNCTIONS, FUNCTIONS_EXACT

MAX_ITEMS = 12


@dataclass
class Step:
    depth: int
    function: str
    args: list = field(default_factory=list)
    result: str = ""
    error: str = ""


@dataclass
class SubTaskTrace:
    name: str
    kind: str
    template: str
    parameters: list
    formula: str  # parameters substituted, absolute names, this patrol


@dataclass
class Trace:
    task_formula: str
    subtasks: list
    formula: str  # the complete formula evaluated for this patrol
    syntax_error: str | None
    steps: list
    value: object  # the raw result before post-processing
    cell: object  # the final result cell, as in the results
    #: Formulas with a stray (decimal) comma, ``legacy_formula.stray_commas``;
    #: shown whatever the rules, an error cell under R9.
    stray_commas: list = field(default_factory=list)


def show(value):
    """A short readable text for a value in the trace."""
    if isinstance(value, Decimal):
        text = format(value.normalize(), "f") if value == value.to_integral() else str(value)
        return text
    if isinstance(value, dict):
        items = list(value.items())
        shown = ", ".join(f"{k}: {show(v)}" for k, v in items[:MAX_ITEMS])
        more = f", … (+{len(items) - MAX_ITEMS})" if len(items) > MAX_ITEMS else ""
        return "{" + shown + more + "}"
    if isinstance(value, list | tuple):
        shown = ", ".join(show(v) for v in value[:MAX_ITEMS])
        more = f", … (+{len(value) - MAX_ITEMS})" if len(value) > MAX_ITEMS else ""
        return "[" + shown + more + "]"
    if value is None:
        return "None"
    return str(value)


def _function_name(node):
    if (
        isinstance(node, Subscript)
        and isinstance(node.target, Name)
        and node.target.name == "f"
        and isinstance(node.key, Const)
    ):
        return str(node.key.value)
    return "?"


class TracingEvaluation(Evaluation):
    """An evaluation that records function calls (no memoisation, for clarity)."""

    def __init__(self, variables, functions=FUNCTIONS):
        super().__init__(variables, functions)
        self.steps = []
        self._depth = 0

    def _eval(self, node, patrol, dependent):
        return self._eval_node(node, patrol, dependent)

    def _eval_node(self, node, patrol, dependent):
        if not isinstance(node, Call):
            return super()._eval_node(node, patrol, dependent)
        name = _function_name(node.function)
        if name == "num":  # number literals: not interesting
            return super()._eval_node(node, patrol, dependent)
        step = Step(self._depth, name)
        self.steps.append(step)
        self._depth += 1
        try:
            function = self._eval(node.function, patrol, dependent)
            args = [self._eval(a, patrol, dependent) for a in node.args]
            step.args = [show(a) for a in args]
            result = function(*args)
        except KeyError as exc:
            step.error = f"S ({exc})"
            raise
        except Exception as exc:
            step.error = f"{type(exc).__name__}: {exc}"
            raise
        finally:
            self._depth -= 1
        step.result = show(result)
        return result


def trace(competition, series, task, patrol):
    """Trace ``task`` for ``patrol`` (engine model objects of ``competition``)."""
    number = str(patrol.number)
    subtasks = [
        SubTaskTrace(
            name=st.name,
            kind=st.type,
            template=st.formula,
            parameters=list(st.parameters),
            formula=subtask_formula(task, st, number),
        )
        for st in task.subtasks
    ]
    compiled = compile_formula(task_formula(task))
    functions = FUNCTIONS_EXACT if competition.rules.exact_arithmetic else FUNCTIONS
    evaluation = TracingEvaluation(variable_tree(series, _Inputs(competition)), functions)
    value = evaluation.evaluate(compiled, number)
    result = calculate_series(competition, series)
    index = series.tasks.index(task)
    cell = next((row.cells[index] for row in result.rows if row.patrol is patrol), None)
    return Trace(
        task_formula=task.formula,
        subtasks=subtasks,
        formula=task_formula(task, number),
        syntax_error=compiled.error,
        steps=evaluation.steps,
        value=value,  # a number, "S" (NOT_ENTERED) or None (ERROR)
        cell=cell,
        stray_commas=stray_commas(task),
    )
