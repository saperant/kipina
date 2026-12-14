"""Parse formula expressions into a tree. No ``eval``.

Legacy Kipa turned a formula into Python source with a series of regular
expressions and ran it with ``eval``. Which parts of a formula count as a
number, a variable path or a function call was decided by those regular
expressions, including some surprising cases (``x*.5`` is a list, a path
segment that is a number only counts at the end of a path, …). To reproduce
every result exactly, :func:`legacy_rewrite` applies the same rewrites, and
:func:`parse` then parses the rewritten text with a small hand-written parser
for the subset of Python expression syntax that can occur. The tree is
evaluated by :mod:`scoring.evaluator`; nothing is ever executed as code.

Names in the rewritten text: ``m`` is the variable tree and ``f`` the
function table, e.g. ``f['max'](m['task']['a']['a']['12'], f['num']('0'))``.
"""

import re
from dataclasses import dataclass

from .runtime import Num


class FormulaSyntaxError(ValueError):
    pass


# --- Legacy text rewrites (taulukkolaskin.laske) ------------------------------

_OPER = r"-+*/(,\[<>="
# A name starts with a letter or _ and goes on with letters, digits and _.
# Legacy Kipa (Python 2 eval) allowed ASCII letters only; Kipinä allows any
# letter, so tasks may be named e.g. "Öljyntorjunta". For ASCII text these are
# the very same patterns as legacy's [a-zA-Z_] and [a-zA-Z_0-9].
_START = r"[^\W\d]"
_NUM = r"-?\d+([.]\d+)?"

_REWRITES = [
    # Number literals -> num('…')
    (
        re.compile(r"((?<![^" + _OPER + "])" + _NUM + ")(?=[" + _OPER + "]|$|]|[)])"),
        r"num('\g<1>')",
    ),
    # .x. -> ['x'].
    (re.compile(r"\.(" + _START + r"\w*)(?=\.)"), r"['\g<1>']"),
    # .x -> ['x']
    (re.compile(r"\.(" + _START + r"\w*)"), r"['\g<1>']"),
    # .12 -> ['12']
    (re.compile(r"\.(\d+)(?=[" + _OPER + "]|$|]|[)])"), r"['\g<1>']"),
    # x[ -> m['x'][
    (re.compile(r"(?<=[" + _OPER + r"])(\w+(?=[\[]))"), r"m['\g<1>']"),
    # x -> m['x']
    (re.compile(r"(" + _START + r"\w*(?![\w.(]|[\['']))"), r"m['\g<1>']"),
    # x( -> f['x'](
    (re.compile(r"(" + _START + r"\w*(?![\w.]|[\['']))"), r"f['\g<1>']"),
]
_MINUS_ZERO = re.compile(r"([-][0](?![0-9.]))")


def legacy_rewrite(expression: str) -> str:
    """Pre-process and rewrite a formula exactly as legacy Kipa did before eval."""
    text = expression.replace("\n", "").replace("\r", "").replace(" ", "")
    text = _MINUS_ZERO.sub("", text)
    for pattern, replacement in _REWRITES:
        text = pattern.sub(replacement, text)
    return text


# --- Stray commas -------------------------------------------------------------


def stray_comma(text):
    """Position of the first comma outside a call's or a list's brackets, or None.

    In Finnish a decimal comma is natural, but in a formula a comma only
    separates the arguments of a call (``max(a,b)``) or the items of a list
    (``[0,a]``). Anywhere else it makes a tuple: ``(a*0,25)`` is ``(a*0, 25)``,
    and since sub-task formulas are substituted into the template as text,
    ``a*0,2`` as points became ``max([0,a*0,2])`` = 2. Such a comma is never
    what was meant. Bracket kinds: ``[`` is a list; ``(`` after a name,
    ``)`` or ``]`` is a call, any other ``(`` only groups.
    """
    stack = []
    previous = ""
    for position, char in enumerate(text or ""):
        if char == "[":
            stack.append(True)
        elif char == "(":
            stack.append(
                bool(previous) and (previous in ")]" or previous.isalnum() or previous == "_")
            )
        elif char in ")]":
            if stack:
                stack.pop()
        elif char == "," and not (stack and stack[-1]):
            return position
        if not char.isspace():
            previous = char
    return None


# --- Tree --------------------------------------------------------------------


@dataclass(frozen=True, eq=False)
class Node:
    pass


@dataclass(frozen=True, eq=False)
class Const(Node):
    value: object  # str, int or Num (a Decimal; never a binary float)


@dataclass(frozen=True, eq=False)
class Name(Node):
    name: str


@dataclass(frozen=True, eq=False)
class Subscript(Node):
    target: Node
    key: Node


@dataclass(frozen=True, eq=False)
class Call(Node):
    function: Node
    args: tuple


@dataclass(frozen=True, eq=False)
class ListDisplay(Node):
    items: tuple


@dataclass(frozen=True, eq=False)
class TupleDisplay(Node):
    items: tuple


@dataclass(frozen=True, eq=False)
class BinOp(Node):
    op: str
    left: Node
    right: Node


@dataclass(frozen=True, eq=False)
class UnaryOp(Node):
    op: str
    operand: Node


@dataclass(frozen=True, eq=False)
class Compare(Node):
    first: Node
    rest: tuple  # ((op, Node), ...)


# --- Tokenizer ---------------------------------------------------------------

_TOKEN = re.compile(
    r"""
    (?P<string>'[^'\\]*')
  | (?P<number>(?:\d+\.\d*|\.\d+|\d+)(?:[eE][-+]?\d+)?)
  | (?P<name>[^\W\d]\w*)
  | (?P<op>\*\*|//|<=|>=|==|!=|[-+*/%<>()\[\],])
    """,
    re.VERBOSE,
)


def _tokenize(text):
    tokens = []
    pos = 0
    while pos < len(text):
        match = _TOKEN.match(text, pos)
        if not match:
            raise FormulaSyntaxError(f"Unexpected {text[pos]!r} at {pos}")
        kind = match.lastgroup
        tokens.append((kind, match.group(), pos))
        pos = match.end()
    tokens.append(("end", "", pos))
    return tokens


# --- Parser (Python expression precedence) -----------------------------------

_COMPARISON = {"<", ">", "<=", ">=", "==", "!="}


class _Parser:
    def __init__(self, text):
        self.tokens = _tokenize(text)
        self.i = 0

    def peek(self):
        return self.tokens[self.i]

    def take(self):
        token = self.tokens[self.i]
        self.i += 1
        return token

    def accept(self, value):
        if self.peek()[0] == "op" and self.peek()[1] == value:
            self.i += 1
            return True
        return False

    def expect(self, value):
        if not self.accept(value):
            kind, text, pos = self.peek()
            raise FormulaSyntaxError(f"Expected {value!r} at {pos}, got {text!r}")

    def parse(self):
        node = self.comparison()
        if self.peek()[0] != "end":
            raise FormulaSyntaxError(f"Unexpected {self.peek()[1]!r} at {self.peek()[2]}")
        return node

    def comparison(self):
        first = self.arith()
        rest = []
        while self.peek()[0] == "op" and self.peek()[1] in _COMPARISON:
            op = self.take()[1]
            rest.append((op, self.arith()))
        return Compare(first, tuple(rest)) if rest else first

    def arith(self):
        node = self.term()
        while self.peek()[0] == "op" and self.peek()[1] in ("+", "-"):
            op = self.take()[1]
            node = BinOp(op, node, self.term())
        return node

    def term(self):
        node = self.factor()
        while self.peek()[0] == "op" and self.peek()[1] in ("*", "/", "//", "%"):
            op = self.take()[1]
            node = BinOp(op, node, self.factor())
        return node

    def factor(self):
        if self.peek()[0] == "op" and self.peek()[1] in ("+", "-"):
            op = self.take()[1]
            return UnaryOp(op, self.factor())
        return self.power()

    def power(self):
        node = self.primary()
        if self.accept("**"):
            return BinOp("**", node, self.factor())
        return node

    def primary(self):
        node = self.atom()
        while True:
            if self.accept("("):
                node = Call(node, tuple(self.items(")")))
            elif self.accept("["):
                key = self.subscript_key()
                self.expect("]")
                node = Subscript(node, key)
            else:
                return node

    def subscript_key(self):
        first = self.comparison()
        if self.accept(","):
            items = [first]
            while not (self.peek()[0] == "op" and self.peek()[1] == "]"):
                items.append(self.comparison())
                if not self.accept(","):
                    break
            return TupleDisplay(tuple(items))
        return first

    def items(self, closing):
        """Comma-separated expressions up to ``closing``; trailing comma allowed."""
        items = []
        while not self.accept(closing):
            items.append(self.comparison())
            if not self.accept(","):
                self.expect(closing)
                break
        return items

    def atom(self):
        kind, text, pos = self.take()
        if kind == "string":
            return Const(text[1:-1])
        if kind == "number":
            if re.fullmatch(r"\d+", text):
                if len(text) > 1 and text[0] == "0" and text.strip("0"):
                    raise FormulaSyntaxError(f"Leading zeros in {text!r}")
                return Const(int(text))
            # Legacy eval made a binary float of a literal the rewrites left
            # alone (``5.``, ``1e3``), and Decimal + float raised TypeError,
            # which legacy swallowed into 0. Here it is a Decimal like ``5``.
            return Const(Num(text))
        if kind == "name":
            return Name(text)
        if kind == "op" and text == "(":
            if self.accept(")"):
                return TupleDisplay(())
            first = self.comparison()
            if self.accept(","):
                items = [first]
                while not self.accept(")"):
                    items.append(self.comparison())
                    if not self.accept(","):
                        self.expect(")")
                        break
                return TupleDisplay(tuple(items))
            self.expect(")")
            return first
        if kind == "op" and text == "[":
            return ListDisplay(tuple(self.items("]")))
        raise FormulaSyntaxError(f"Unexpected {text!r} at {pos}")


def parse(rewritten: str) -> Node:
    """Parse text produced by :func:`legacy_rewrite` into a tree."""
    return _Parser(rewritten).parse()
