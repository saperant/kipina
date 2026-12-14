"""The points curve of a sub-task's time limit (aikaraja), drawn as SVG.

A sub-task with a time limit (see ``task_editor.TIME_LIMIT``) keeps full
points up to the allowed time; after it the points fall linearly to zero at
the given overtime. The chart shows that curve with the key times marked:
the allowed time (full points), half way (half points) and the zero point.
It is drawn automatically from the sub-task's parameters, in the task editor
and wherever a task's definition is shown.

All arithmetic is Decimal; SVG coordinates are rounded to 0.1.
"""

from dataclasses import dataclass
from decimal import Decimal, InvalidOperation

from django.utils.formats import localize

from . import entry
from .task_editor import TARGET, TIME_LIMIT, _compact

# Plot area inside the SVG viewBox (0 0 WIDTH HEIGHT).
WIDTH, HEIGHT = 360, 170
LEFT, RIGHT, TOP, BOTTOM = 56, 344, 16, 130
TWO = Decimal(2)


@dataclass
class Tick:
    x: Decimal
    label: str


@dataclass
class TimeChart:
    allowed: Decimal  # seconds; 0 when the overtime is entered directly
    zero: Decimal  # overtime (seconds) that gives zero points
    points: Decimal | None  # full points, if known (else "full")
    overtime: bool  # the x axis is the overtime, not the time

    # -- times -----------------------------------------------------------
    @property
    def start(self):
        """Left end of the x axis: some flat full-points time before the limit."""
        return max(Decimal(0), self.allowed - self.zero)

    @property
    def end(self):
        return self.allowed + self.zero * Decimal("1.5")

    @property
    def half_time(self):
        return self.allowed + self.zero / TWO

    @property
    def zero_time(self):
        return self.allowed + self.zero

    # -- labels ----------------------------------------------------------
    def time_text(self, seconds):
        return format_time(seconds, short=self.overtime)

    @property
    def full_text(self):
        return localize(_plain(self.points)) if self.points is not None else ""

    @property
    def half_text(self):
        return localize(_plain(self.points / TWO)) if self.points is not None else ""

    # -- geometry --------------------------------------------------------
    def x(self, seconds):
        span = self.end - self.start
        return _round(LEFT + (RIGHT - LEFT) * (seconds - self.start) / span)

    @property
    def y_full(self):
        return Decimal(TOP + 12)

    @property
    def y_half(self):
        return (self.y_full + BOTTOM) / TWO

    @property
    def y_zero(self):
        return Decimal(BOTTOM)

    @property
    def path(self):
        """The curve as an SVG polyline: flat, linear drop, zero."""
        points = [
            (self.x(self.start), self.y_full),
            (self.x(self.allowed), self.y_full),
            (self.x(self.zero_time), self.y_zero),
            (self.x(self.end), self.y_zero),
        ]
        return " ".join(f"{x},{y}" for x, y in points)

    @property
    def ticks(self):
        ticks = [
            Tick(self.x(self.allowed), self.time_text(self.allowed)),
            Tick(self.x(self.half_time), self.time_text(self.half_time)),
            Tick(self.x(self.zero_time), self.time_text(self.zero_time)),
        ]
        return ticks

    # Constants for the template.
    width, height = WIDTH, HEIGHT
    left, right, top, bottom = LEFT, RIGHT, TOP, BOTTOM


def _round(value):
    return Decimal(value).quantize(Decimal("0.1"))


def _plain(value):
    """A Decimal without needless trailing zeros (5.00 → 5, 2.50 → 2.5)."""
    if value == value.to_integral():
        return value.quantize(Decimal(1))
    return value.normalize()


def format_time(seconds, short=False):
    """Seconds as h:mm:ss (``short``: mm:ss); a half second as ",5"."""
    whole = int(seconds)
    fraction = seconds - whole
    if short:
        text = f"{whole // 60}:{whole % 60:02d}"
    else:
        text = f"{whole // 3600}:{whole % 3600 // 60:02d}:{whole % 60:02d}"
    if fraction:
        text += localize(_plain(fraction))[1:]  # "0,5" → ",5"
    return text


def _decimal(text):
    try:
        value = Decimal(str(text).strip())
    except (InvalidOperation, ValueError):
        return None
    return value if value.is_finite() else None


def _make(allowed, zero, points, overtime):
    if allowed is None or zero is None or zero <= 0 or allowed < 0:
        return None
    if points is not None and points <= 0:
        points = None
    return TimeChart(allowed, zero, points, overtime)


def for_subtask(subtask):
    """The chart of a stored sub-task's time limit, or None if it has none."""
    formula = _compact(subtask.formula)
    if not formula.endswith(")" + TIME_LIMIT):
        return None
    params = {p.name: p.value for p in subtask.parameters.all()}
    if "aikaraja_raja" not in params or "aikaraja_nolla" not in params:
        return None
    allowed = _decimal(params["aikaraja_raja"])
    overtime = allowed == 0 and _overtime_input(subtask)
    return _make(allowed, _decimal(params["aikaraja_nolla"]), _points(params), overtime)


def _overtime_input(subtask):
    inputs = list(subtask.inputs.all())
    return bool(inputs) and inputs[-1].kind == "mmss"


def _points(params):
    """The full points before the time limit, if a plain number."""
    return _decimal(params.get(TARGET, "")) if TARGET in params else None


def for_data(data):
    """The chart of a sub-task being edited (``SubTaskData``), or None."""
    if data.kind == "custom" or not (data.kind == "ta" or data.time_limit):
        return None
    try:
        zero = _decimal(entry.parse("mmss", data.zero_overtime) or "")
        if data.time_mode == "overtime":
            allowed = Decimal(0)
        else:
            allowed = _decimal(entry.parse("aika", data.allowed_time) or "")
        points = _decimal(entry.parse("piste", data.points) or "") if data.points else None
    except entry.InvalidValue:
        return None
    if data.kind in ("kp", "pk"):
        points = None
    return _make(allowed, zero, points, data.time_mode == "overtime")
