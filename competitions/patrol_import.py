"""Importing patrols from a registration list (CSV or Excel, e.g. from Kuksa).

The file's columns are mapped to patrol fields; the mapping is guessed from
the header row by ``HEADERS`` (edit it when the export's columns are known)
and can be changed on the page. Patrols can be imported in several batches:
a patrol is found by number in the series when the file has numbers,
otherwise by name. Ones already there are skipped; when the information
differs, the file's replaces the old and the user is told.
"""

from dataclasses import dataclass, field
from decimal import Decimal, DecimalException

from django.db import transaction
from django.db.models import Max
from django.utils.translation import gettext as _

from . import checking
from .models import Patrol, Series

# The header texts are guesses until real Kuksa exports have been seen;
# adjust them here when the export's layout is known.
# Patrol field -> header texts that mean it (compared in lower case).
HEADERS = {
    "series": ["sarja", "kilpailusarja", "series"],
    "number": ["numero", "nro", "vartionumero", "kilpailunumero", "number", "no."],
    "name": ["vartio", "vartion nimi", "nimi", "joukkue", "joukkueen nimi", "name", "patrol"],
    "group": ["lippukunta", "lpk", "scout group", "group"],
    "district": ["piiri", "district"],
}
FIELDS = list(HEADERS)
MAX_LENGTH = 200  # name, group and district


def guess_columns(header):
    """{field: column index} for the header cells that match ``HEADERS``."""
    lowered = [cell.strip().lower() for cell in header]
    guess = {}
    for name, aliases in HEADERS.items():
        for alias in aliases:  # the first alias found wins: they are in order of preference
            if alias in lowered and lowered.index(alias) not in guess.values():
                guess[name] = lowered.index(alias)
                break
    return guess


@dataclass
class Row:
    line: int  # 1-based row in the file
    series_name: str
    number: int | None
    name: str
    group: str
    district: str
    patrol: Patrol | None = None  # the existing patrol updated
    # "create", "update" (differs from the competition's patrol: the file wins),
    # "same" (already in the competition), "repeat" (an earlier or later row of
    # the file has the same patrol) or "error"
    action: str = ""
    error: str = ""
    changes: list = field(default_factory=list)  # [Change], when action is "update"
    notes: list = field(default_factory=list)  # other things the user should know

    @property
    def conflict(self):
        """Replaces differing information, or has something else to check."""
        return self.action == "update" or bool(self.notes and self.action != "repeat")


@dataclass
class Change:
    field: str
    label: str
    old: str
    new: str


@dataclass
class Plan:
    rows: list
    new_series: list  # names of series to create

    def count(self, action):
        return sum(1 for r in self.rows if r.action == action)

    @property
    def created(self):
        return self.count("create")

    @property
    def updated(self):
        return self.count("update")

    @property
    def skipped(self):
        """Rows whose patrol is already in the competition or the file."""
        return self.count("same") + self.count("repeat")

    @property
    def errors(self):
        return [r for r in self.rows if r.action == "error"]

    @property
    def conflicts(self):
        return [r for r in self.rows if r.conflict]


def _cell(row, index):
    if index is None or index >= len(row):
        return ""
    return row[index].strip()


def _labels():
    return {"name": _("Name"), "group": _("Scout group"), "district": _("District")}


def _differences(row, other):
    """The fields where ``row`` has a value that differs from ``other``'s
    (an earlier row or a patrol). Empty cells never replace anything."""
    return [
        Change(name, label, getattr(other, name), getattr(row, name))
        for name, label in _labels().items()
        if getattr(row, name) and getattr(row, name) != getattr(other, name)
    ]


def plan_import(competition, table, columns, *, series=None, create_series=False, first_line=2):
    """What importing ``table`` (the rows after the skipped ones; the first is
    row ``first_line`` of the file) would do.

    ``columns`` maps fields to column indexes. Without a series column all
    rows go to ``series``. Patrols can be imported in several batches: a row
    whose patrol is already in the competition (or earlier in the file) with
    the same information is skipped; when the information differs, the file's
    (or the later row's) wins and the row tells what was replaced."""
    existing = {s.name.casefold(): s for s in competition.series.all()}
    patrols, numbers = {}, {}
    for p in Patrol.all_objects.filter(series__competition=competition).select_related("series"):
        patrols.setdefault(p.series_id, []).append(p)
        numbers.setdefault(p.number, []).append(p)
    rows, new_series, seen = [], [], {}
    for line, cells in enumerate(table, start=first_line):
        if not any(cells):
            continue  # an empty row
        series_name = _cell(cells, columns.get("series")) if "series" in columns else series.name
        number_text = _cell(cells, columns.get("number"))
        row = Row(
            line=line,
            series_name=series_name,
            number=None,
            name=_cell(cells, columns.get("name"))[:MAX_LENGTH],
            group=_cell(cells, columns.get("group"))[:MAX_LENGTH],
            district=_cell(cells, columns.get("district"))[:MAX_LENGTH],
        )
        rows.append(row)
        if not row.name:
            row.action, row.error = "error", _("No name.")
            continue
        if not series_name:
            row.action, row.error = "error", _("No series.")
            continue
        target = existing.get(series_name.casefold())
        if target is None:
            if not create_series:
                row.action = "error"
                row.error = _("The competition has no series %(name)s.") % {"name": series_name}
                continue
            if series_name.casefold() not in {n.casefold() for n in new_series}:
                new_series.append(series_name)
        if "number" in columns:
            row.number = _whole_number(number_text)
            if row.number is None:
                row.action, row.error = "error", _("The number is not a whole number.")
                continue
        identity = row.number if row.number is not None else row.name.casefold()
        key = (series_name.casefold(), identity)
        earlier = seen.get(key)
        if earlier is not None:
            differences = _differences(row, earlier)
            if not differences:
                row.action = "repeat"
                row.notes.append(_("The same as row %(line)s.") % {"line": earlier.line})
                continue
            # the later row wins; what it leaves empty stays from the earlier one
            row.notes.append(
                _("Replaces row %(line)s, which had: %(values)s.")
                % {"line": earlier.line, "values": ", ".join(c.old or "–" for c in differences)}
            )
            for name in _labels():
                if not getattr(row, name):
                    setattr(row, name, getattr(earlier, name))
            earlier.action, earlier.patrol, earlier.changes = "repeat", None, []
            earlier.notes = [_("Replaced by row %(line)s.") % {"line": line}]
        seen[key] = row
        candidates = patrols.get(target.pk, []) if target else []
        if row.number is not None:
            row.patrol = next((p for p in candidates if p.number == row.number), None)
        else:
            row.patrol = next(
                (p for p in candidates if p.name.casefold() == row.name.casefold()), None
            )
        if row.patrol is None:
            row.action = "create"
            for other in numbers.get(row.number, []):
                row.notes.append(
                    _("Number %(number)s is also in the series %(series)s (%(name)s).")
                    % {"number": other.number, "series": other.series.name, "name": other.name}
                )
            continue
        row.changes = _differences(row, row.patrol)
        row.action = "update" if row.changes else "same"
    return Plan(rows=rows, new_series=new_series)


def apply_import(competition, plan):
    """Create and update the patrols of ``plan``; rows with errors are skipped."""
    # double entry: one resync of the checked flags at the end, not per patrol
    with transaction.atomic(), checking.paused(competition):
        series = {s.name.casefold(): s for s in competition.series.all()}
        position = competition.series.aggregate(m=Max("position"))["m"] or 0
        for name in plan.new_series:
            position += 1
            series[name.casefold()] = Series.objects.create(
                competition=competition, name=name[:MAX_LENGTH], position=position
            )
        next_number = {}
        for row in plan.rows:
            if row.action == "update":
                for change in row.changes:
                    setattr(row.patrol, change.field, change.new)
                row.patrol.save(update_fields=[change.field for change in row.changes])
            elif row.action == "create":
                target = series[row.series_name.casefold()]
                number = row.number
                if number is None:
                    if target.pk not in next_number:
                        top = (
                            Patrol.all_objects.filter(series=target).aggregate(m=Max("number"))["m"]
                            or 0
                        )
                        next_number[target.pk] = top + 1
                    number = next_number[target.pk]
                    next_number[target.pk] += 1
                elif Patrol.all_objects.filter(series=target, number=number).exists():
                    continue  # appeared after planning
                Patrol.objects.create(
                    series=target,
                    number=number,
                    name=row.name,
                    group=row.group,
                    district=row.district,
                )


def header_row(table):
    """Index of the header row: the first row where two or more columns are
    recognised (files may have title rows above it), else the first row."""
    for index, row in enumerate(table[:20]):
        if len(guess_columns(row)) >= 2:
            return index
    return 0


#: The database's integer range (larger numbers would fail at saving).
MAX_PATROL_NUMBER = 2**31 - 1


def _whole_number(text):
    """A patrol number as typed or exported by a spreadsheet ("12", "12.0", "12,0").

    Not via float: "12.7" is not silently 12, and "1e400" is not an overflow."""
    try:
        value = Decimal(text.strip().replace(",", "."))
    except DecimalException:
        return None
    if not value.is_finite() or value != value.to_integral_value():
        return None
    if not 0 <= value <= MAX_PATROL_NUMBER:
        return None
    return int(value)
