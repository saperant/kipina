"""Runtime values and functions of the formula language.

This is a deliberate, behaviour-preserving port of legacy Kipa's
``laskentatyypit.py`` and ``funktiot.py``. Old competitions must give
identical results, including in odd corner cases, and those corner cases are
defined by how these Python types interact (which operations silently drop a
patrol, when a string becomes 0, and so on). So the value types keep their
legacy semantics; only the names and the surrounding machinery are new. Do
not "simplify" anything here without checking the golden tests.

Value types:

* :class:`Num` – a Decimal that can operate with sets and lists (legacy
  ``DictDecimal``). Number literals and numeric inputs are ``Num``.
  Operations on plain ``Decimal`` (e.g. the result of unary minus) follow
  Python's normal rules, as in legacy.
* :class:`Set` – patrol number → value (legacy ``MathDict``). Operations are
  element-wise; with another set, over the intersection of keys. Elements
  whose operation raises TypeError are dropped.
* :class:`Vec` – a list operating element-wise (legacy ``MathList``).
* :class:`VecSet` – patrol number → list (legacy ``MathListDict``).
* ``str`` – non-numeric inputs such as ``"h"`` and ``"e"``.
"""

from decimal import ROUND_CEILING, ROUND_FLOOR, ROUND_HALF_UP, Decimal, getcontext


class Missing(KeyError):  # noqa: N818 - a signal, not an error
    """A value the formula needs is not available. Shown as ``S``.

    Legacy Kipa signalled this with ``KeyError`` (any KeyError during
    evaluation means ``S``), so this is one: missing inputs, unknown names,
    unknown functions and aggregates over empty sets.
    """


class _ElementWise:
    def __add__(self, other):
        return self.operate_to_all(lambda a, b: a + b, other)

    def __radd__(self, other):
        return self.operate_to_all(lambda a, b: a + b, other)

    def __sub__(self, other):
        return self.operate_to_all(lambda a, b: a - b, other)

    def __rsub__(self, other):
        return self.operate_to_all(lambda a, b: b - a, other)

    def __mul__(self, other):
        return self.operate_to_all(lambda a, b: a * b, other)

    def __rmul__(self, other):
        return self.operate_to_all(lambda a, b: a * b, other)

    def __truediv__(self, other):
        return self.operate_to_all(lambda a, b: a / b, other)

    def __rtruediv__(self, other):
        return self.operate_to_all(lambda a, b: b / a, other)

    def __lt__(self, other):
        return self.operate_to_all(lambda a, b: a < b, other)

    def __le__(self, other):
        return self.operate_to_all(lambda a, b: a <= b, other)

    def __eq__(self, other):
        return self.operate_to_all(lambda a, b: a == b, other)

    def __ne__(self, other):
        return self.operate_to_all(lambda a, b: a != b, other)

    def __gt__(self, other):
        return self.operate_to_all(lambda a, b: a > b, other)

    def __ge__(self, other):
        return self.operate_to_all(lambda a, b: a >= b, other)

    __hash__ = None


class Set(_ElementWise, dict):
    """Patrol number (str) → value."""

    __hash__ = None

    def operate_to_all(self, function2, other):
        result = Set()
        if type(other) is Set:
            for k in self:
                try:
                    result[k] = function2(self[k], other[k])
                except (KeyError, TypeError):
                    pass
        elif type(other) is Vec:
            result = VecSet()
            for k in self:
                try:
                    # Legacy wraps a generator in a list here; kept as is.
                    result[k] = [(function2(self[k], x) for x in other)]
                except (KeyError, TypeError):
                    pass
        else:
            for k in self:
                try:
                    result[k] = function2(self[k], other)
                except (KeyError, TypeError):
                    pass
        return result

    def values_list(self):
        return list(self.values())

    def __str__(self):
        text = "{"
        for k, v in self.items():
            if v:
                text += str(k) + ": " + str(v) + ", "
        return text[:-2] + "}"


class Vec(_ElementWise, list):
    __hash__ = None

    def operate_to_all(self, function2, other, *args):
        if type(other) is Vec:
            return Vec([function2(self[i], other[i], *args) for i in range(len(self))])
        if type(other) is Set:
            result = VecSet()
            for k, v in other.items():
                result[k] = []
                for x in self:
                    try:
                        result[k].append(function2(x, v, *args))
                    except (KeyError, TypeError):
                        pass
            return result
        return Vec([function2(v, other, *args) for v in self])

    def values_list(self):
        return list(self)

    def __str__(self):
        text = "["
        for x in self:
            if x:
                text += str(x) + ", "
        return text[:-2] + "]"


class VecSet(_ElementWise, dict):
    __hash__ = None

    def operate_to_all(self, function2, other, *args):
        result = {}
        if type(other) is VecSet:
            for k, v in self.items():
                for i in range(len(v)):
                    result[k] = []
                    try:
                        result[k].append(function2(v[i], other[k][i], *args))
                    except (KeyError, IndexError, TypeError):
                        pass
        elif type(other) is Vec:
            for k in self:
                try:
                    result[k] = Vec(
                        [function2(self[k][i], other[i], *args) for i in range(len(self[k]))]
                    )
                except (KeyError, TypeError):
                    pass
        elif type(other) is Set:
            for k, v in other.items():
                if k in self:
                    result[k] = []
                    for x in self[k]:
                        try:
                            result[k].append(function2(x, v, *args))
                        except (KeyError, TypeError):
                            pass
        else:
            for k, v in self.items():
                result[k] = []
                for x in v:
                    try:
                        result[k].append(function2(x, other, *args))
                    except (KeyError, TypeError):
                        pass
        return result

    def values_list(self):
        values = []
        for v in self.values():
            values.extend(v)
        return values


class Num(_ElementWise, Decimal):
    """Decimal that operates with sets and lists (legacy ``DictDecimal``)."""

    def operate_to_all(self, function2, other):
        result = Num()
        if type(other) is Set:
            result = Set(other)
            for k in other:
                try:
                    result[k] = function2(self, other[k])
                except (KeyError, TypeError):
                    pass
        elif type(other) is Vec:
            result = Vec([])
            for v in other:
                try:
                    result.append(function2(self, v))
                except (KeyError, TypeError):
                    pass
        else:
            try:
                result = Num(function2(Decimal(self), other))
            except (KeyError, TypeError):
                pass
        return result

    def values_list(self):
        return [self]

    def __repr__(self):
        # Legacy shows numbers inside lists rounded to one decimal.
        return str(self.quantize(Decimal("0.1"), rounding=ROUND_HALF_UP))


# --- Helpers for list functions (legacy karsi, listaksi, run_dict) ----------


def _combine(values, function):
    """Apply ``function`` to corresponding elements of the values (legacy ``karsi``)."""
    combined = []
    index = 0
    more = 1
    while more:
        row = []
        more = 0
        for x in values:
            if hasattr(x, "keys"):
                pass  # sets are not combined (legacy behaviour)
            elif hasattr(x, "__contains__"):
                if len(x) > index and type(x) is not str:
                    more = 1
                    row.append(x[index])
            else:
                row.append(x)
        if more == 0 and index > 0:
            break
        index += 1
        if len(row):
            combined.append(function(*row))
    if len(combined) == 1:
        return combined[0]
    return combined


def _to_list(a, *more):
    """Legacy ``listaksi``: numbers of a set/list, or the value itself."""
    if type(a) is Vec:
        a = list(a)
    values = [a, *more] if len(more) else a

    if type(values) is Num or type(values) is bool:
        values = [values]
    if type(values) is Decimal:
        values = [Num(values)]
    elif type(values) is str:
        return values
    if type(values) is list:
        return [Num(v) if type(v) in (Num, Decimal) else v for v in values]
    try:
        return [Num(v) for v in values.values() if type(v) in (Num, Decimal)]
    except Exception:  # noqa: BLE001 - legacy returns None for anything odd
        return None


def _per_key(is_list_function, function, *params):
    """Legacy ``run_dict``: apply ``function`` per patrol if a parameter is a set."""
    first_set = None
    args = []
    for p in params:
        args.append(Vec(p) if type(p) is list else p)
        if type(p) is Set and not first_set:
            first_set = p
    if not first_set:
        if not is_list_function:
            return function(*args)
        return _combine(args, function)

    result = Set()
    for k in first_set:
        key_args = [p[k] if type(p) is Set and k in p else p for p in args]
        if is_list_function:
            result[k] = _combine(_to_list(*key_args), function)
        else:
            try:
                result[k] = function(*key_args)
            except Exception:  # noqa: BLE001, S110 - legacy drops patrols that fail
                pass
    return result


def call_scalar(function, *params):
    """Call a scalar function (legacy ``suorita``). Failures give 0."""
    try:
        return _per_key(False, function, *params)
    except Exception:  # noqa: BLE001 - legacy behaviour
        return Decimal(0)


def call_list(function, a, *params):
    """Call a list function (legacy ``suorita_lista``)."""
    if len(params) == 0:
        if type(a) not in (bool, Decimal, Num) and len(a) == 0:
            raise Missing("empty set")
        if type(a) is str:
            return None
        if type(a) is Decimal or type(a) is bool:
            return _combine(_to_list(a), function)
        if type(a) is list:
            return _combine(a, function)
        return _combine(_to_list(a.values_list()), function)
    return _per_key(True, function, a, *params)


# --- Function library (legacy funktiot.py) ----------------------------------


def _min(*values):
    return min(values) if len(values) == 1 else min(*values)


def _max(*values):
    return max(values) if len(values) == 1 else max(*values)


def _median(*values):
    ordered = sorted(values)
    if len(ordered) % 2 == 1:
        return Num(ordered[(len(ordered) + 1) // 2 - 1])
    lower = Num(ordered[len(ordered) // 2 - 1])
    upper = Num(ordered[len(ordered) // 2])
    return Num(lower + upper) / 2


def _mean(*values):
    total = Num(0)
    for x in values:
        total = total + x
    return total / len(values)


def _sum(*values):
    total = Num(0)
    for v in values:
        if v and type(v) is not str:
            total = total + v
    return total


def _interpolate(x, x1, y1, x2, y2=0):
    """Point on the line through (x1, y1) and (x2, y2), clamped to [0, y1].

    As legacy, this divides before multiplying, so a result that is exactly
    halfway between tenths can come out a hair low (3/4 → 0.7499…9) and
    round down. :func:`_interpolate_exact` (new rules, R8) multiplies first.
    """
    return call_list(_max, Num(0), call_list(_min, y1, (y1 - y2) / (x1 - x2) * (x - x2)))


def _interpolate_exact(x, x1, y1, x2, y2=0):
    """:func:`_interpolate`, multiplying before dividing: exact halves stay exact."""
    return call_list(_max, Num(0), call_list(_min, y1, (y1 - y2) * (x - x2) / (x1 - x2)))


def _time_interval(start, end):
    """Seconds from start to end; crossing midnight adds 24 hours."""
    result = end - start
    if result < Num("0"):
        result = result + Num("86400")
    return result


def _if(condition, a, b):
    return a if condition else b


def _to_step(x, step, rounding):
    """``x`` rounded to a whole multiple of ``step`` (Decimal throughout).

    Dividing by the step and multiplying back is exact for the steps people
    use (60, 0.5, 0.1), so ``ceil(a, 60)`` is a time rounded up to whole
    minutes. A step that is not positive is an error (and, as for every
    function, gives 0).
    """
    step = Decimal(step)
    if not step > 0:
        raise ValueError("step must be positive")
    return Num((Decimal(x) / step).quantize(Decimal(1), rounding=rounding) * step)


def _floor(x, step=None):
    """Round down to a whole number, or to a multiple of ``step`` (Kipinä)."""
    if step is None:  # legacy, one argument
        return x.quantize(Num("1."), rounding=ROUND_FLOOR)
    return _to_step(x, step, ROUND_FLOOR)


def _ceil(x, step=None):
    """Round up to a whole number, or to a multiple of ``step`` (Kipinä)."""
    if step is None:  # legacy, one argument
        return x.quantize(Num("1."), rounding=ROUND_CEILING)
    return _to_step(x, step, ROUND_CEILING)


def _round(x, decimals=0):
    """Round half up (as results are) to ``decimals`` decimals (Kipinä).

    Negative ``decimals`` round to tens, hundreds…: ``round(x, -1)``.
    """
    decimals = Decimal(decimals)
    if decimals != decimals.to_integral_value():
        raise ValueError("decimals must be a whole number")
    return _to_step(x, Decimal(1).scaleb(-int(decimals)), ROUND_HALF_UP)


# The decimal context is looked up at call time: it is per thread, and a
# context captured at import would be shared by every thread of a server.


def _sqrt(x):
    return getcontext().sqrt(x)


def _exp(x):
    return getcontext().exp(x)


def _remainder(a, b):
    return getcontext().remainder(a, b)


def _power(a, b, modulo=None):
    return getcontext().power(a, b, modulo)


def _log10(x):
    return getcontext().log10(x)


def _ln(x):
    return getcontext().ln(x)


SCALAR_FUNCTIONS = {
    "interpoloi": _interpolate,
    "abs": abs,
    "aikavali": _time_interval,
    "floor": _floor,
    "ceil": _ceil,
    "round": _round,
    "sqrt": _sqrt,
    "exp": _exp,
    "mod": _remainder,
    "pow": _power,
    "power": _power,
    "log": _log10,
    "ln": _ln,
    "if": _if,
}

LIST_FUNCTIONS = {
    "pienin": _min,
    "min": _min,
    "suurin": _max,
    "max": _max,
    "sum": _sum,
    "med": _median,
    "kesk": _mean,
    "mean": _mean,
}


def _scalar(function):
    return lambda *args: call_scalar(function, *args)


def _listf(function):
    return lambda *args: call_list(function, *args)


#: The function namespace of formulas (legacy ``f``). A Set, so an unknown
#: function name raises KeyError and the formula shows ``S``, as in legacy.
FUNCTIONS = Set(
    {"num": Num}
    | {name: _scalar(fn) for name, fn in SCALAR_FUNCTIONS.items()}
    | {name: _listf(fn) for name, fn in LIST_FUNCTIONS.items()}
)

#: :data:`FUNCTIONS` with exact interpolation (new rules, R8).
FUNCTIONS_EXACT = Set(FUNCTIONS | {"interpoloi": _scalar(_interpolate_exact)})
