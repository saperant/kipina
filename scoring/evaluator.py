"""Evaluate parsed formulas.

A formula is compiled once per task (not per patrol). The patrol number is a
placeholder (:data:`PATROL`) in the compiled tree and is filled in at
evaluation time. Sub-trees that do not depend on the patrol, such as the
median of all patrols' times, are evaluated once per series and reused (see
:class:`Evaluation`), which makes large competitions fast.

Results follow legacy Kipa:

* a value (``Decimal``; sometimes a set or list for odd formulas),
* :data:`NOT_ENTERED` (``"S"``) if anything the formula needs is missing
  (any ``KeyError`` during evaluation),
* :data:`ERROR` (``None``) for every other failure (division by zero,
  syntax error, type error, …).
"""

import operator
from dataclasses import dataclass, field
from decimal import Decimal
from functools import lru_cache

from . import parser
from .parser import (
    BinOp,
    Call,
    Compare,
    Const,
    ListDisplay,
    Name,
    Node,
    Subscript,
    TupleDisplay,
    UnaryOp,
)
from .runtime import FUNCTIONS, Num

NOT_ENTERED = "S"
ERROR = None

#: Placeholder written into formulas where the patrol number goes. Digits,
#: so that the legacy text rewrites treat it exactly like a patrol number.
PATROL = "90817263544536271809"

_BINARY = {
    "+": operator.add,
    "-": operator.sub,
    "*": operator.mul,
    "/": operator.truediv,
    "//": operator.floordiv,
    "%": operator.mod,
    "**": operator.pow,
}
_COMPARE = {
    "<": operator.lt,
    ">": operator.gt,
    "<=": operator.le,
    ">=": operator.ge,
    "==": operator.eq,
    "!=": operator.ne,
}
_UNARY = {"-": operator.neg, "+": operator.pos}


@dataclass(frozen=True, eq=False)
class PatrolText(Node):
    """A literal containing the patrol placeholder (a path key or number)."""

    template: object  # str, int or Decimal with PATROL inside


class _Raised:
    """A remembered exception of a patrol-independent sub-tree."""

    def __init__(self, exc):
        self.exc = exc


@dataclass
class Compiled:
    """A formula ready for evaluation, or the reason it could not be parsed."""

    source: str
    tree: Node | None
    error: str | None = None
    # Node -> True if it (or a child) depends on the patrol.
    patrol_dependent: dict = field(default_factory=dict)


@lru_cache(maxsize=4096)
def compile_formula(expression: str) -> Compiled:
    """Rewrite and parse a full (absolute) formula. Cached by formula text.

    The same text always gives the same tree, so the cache never needs
    invalidating; it only saves re-parsing.
    """
    try:
        tree = _mark_patrol(parser.parse(parser.legacy_rewrite(expression)))
        compiled = Compiled(expression, tree)
        _dependency(tree, compiled.patrol_dependent)
    except parser.FormulaSyntaxError as exc:
        return Compiled(expression, None, str(exc))
    except RecursionError:  # brackets nested hundreds deep
        return Compiled(expression, None, "nested too deeply")
    return compiled


def _mark_patrol(node):
    """Replace literals containing the patrol placeholder with PatrolText."""
    if isinstance(node, Const):
        if PATROL in str(node.value):
            return PatrolText(node.value)
        return node
    if isinstance(node, Subscript):
        return Subscript(_mark_patrol(node.target), _mark_patrol(node.key))
    if isinstance(node, Call):
        return Call(_mark_patrol(node.function), tuple(_mark_patrol(a) for a in node.args))
    if isinstance(node, ListDisplay | TupleDisplay):
        return type(node)(tuple(_mark_patrol(a) for a in node.items))
    if isinstance(node, BinOp):
        return BinOp(node.op, _mark_patrol(node.left), _mark_patrol(node.right))
    if isinstance(node, UnaryOp):
        return UnaryOp(node.op, _mark_patrol(node.operand))
    if isinstance(node, Compare):
        return Compare(
            _mark_patrol(node.first), tuple((op, _mark_patrol(n)) for op, n in node.rest)
        )
    return node


def _children(node):
    if isinstance(node, Subscript):
        return (node.target, node.key)
    if isinstance(node, Call):
        return (node.function, *node.args)
    if isinstance(node, ListDisplay | TupleDisplay):
        return node.items
    if isinstance(node, BinOp):
        return (node.left, node.right)
    if isinstance(node, UnaryOp):
        return (node.operand,)
    if isinstance(node, Compare):
        return (node.first, *(n for _, n in node.rest))
    return ()


def _dependency(node, result):
    dependent = isinstance(node, PatrolText)
    for child in _children(node):
        dependent = _dependency(child, result) or dependent
    result[node] = dependent
    return dependent


class Evaluation:
    """Evaluates formulas of one series against one variable tree.

    Results of patrol-independent sub-trees are remembered for the lifetime
    of this object (one series calculation), keyed by tree node.
    """

    def __init__(self, variables, functions=FUNCTIONS):
        self.variables = variables
        self.functions = functions
        self._memo = {}

    def evaluate(self, compiled: Compiled, patrol_number: str):
        """Evaluate for one patrol. Returns a value, NOT_ENTERED or ERROR."""
        if compiled.tree is None:
            return ERROR
        try:
            result = self._eval(compiled.tree, patrol_number, compiled.patrol_dependent)
        except KeyError:
            return NOT_ENTERED
        except Exception:  # noqa: BLE001 - every other failure is an error cell
            return ERROR
        if type(result) is Num:
            return Decimal(result)
        return result

    def _eval(self, node, patrol, dependent):
        if dependent.get(node, True):
            return self._eval_node(node, patrol, dependent)
        # Patrol-independent: compute once per series. Nodes hash by identity.
        try:
            value = self._memo[node]
        except KeyError:
            try:
                value = self._eval_node(node, patrol, dependent)
            except Exception as exc:
                self._memo[node] = _Raised(exc)
                raise
            self._memo[node] = value
            return value
        if isinstance(value, _Raised):
            raise value.exc
        return value

    def _eval_node(self, node, patrol, dependent):  # noqa: C901, PLR0911
        ev = self._eval
        if isinstance(node, Const):
            return node.value
        if isinstance(node, PatrolText):
            template = node.template
            text = str(template).replace(PATROL, patrol)
            if isinstance(template, str):
                return text
            return Num(text) if isinstance(template, Decimal) else int(text)
        if isinstance(node, Name):
            if node.name == "m":
                return self.variables
            if node.name == "f":
                return self.functions
            raise NameError(node.name)
        if isinstance(node, Subscript):
            target = ev(node.target, patrol, dependent)
            return target[ev(node.key, patrol, dependent)]
        if isinstance(node, Call):
            function = ev(node.function, patrol, dependent)
            args = [ev(a, patrol, dependent) for a in node.args]
            return function(*args)
        if isinstance(node, ListDisplay):
            return [ev(a, patrol, dependent) for a in node.items]
        if isinstance(node, TupleDisplay):
            return tuple(ev(a, patrol, dependent) for a in node.items)
        if isinstance(node, BinOp):
            left = ev(node.left, patrol, dependent)
            right = ev(node.right, patrol, dependent)
            return _BINARY[node.op](left, right)
        if isinstance(node, UnaryOp):
            return _UNARY[node.op](ev(node.operand, patrol, dependent))
        if isinstance(node, Compare):
            left = ev(node.first, patrol, dependent)
            result = True
            for op, right_node in node.rest:
                right = ev(right_node, patrol, dependent)
                result = _COMPARE[op](left, right)
                if not result:
                    return result
                left = right
            return result
        raise TypeError(f"Unknown node {node!r}")
