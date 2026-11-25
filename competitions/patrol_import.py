"""Importing patrols from a registration list (e.g. Kuksa's Excel export).

The file's columns are mapped to patrol fields; the mapping is guessed from
the header row by ``HEADERS`` (edit it when the export's columns are known)
and can be changed on the page. Importing again updates the patrols found:
by number in the series when the file has numbers, otherwise by name.
"""

from dataclasses import dataclass, field

from django.db import transaction
from django.db.models import Max
from django.utils.translation import gettext as _

from .models import Patrol, Series

# TODO: When the first real Kuksa exports can be tested: check these headers
# against them, and consider linking the patrols to rankings and selections
# from a column of the file (e.g. a district championship or rovers), if the
# export has one.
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
    action: str = ""  # "create", "update", "same" or "error"
    error: str = ""
    changes: list = field(default_factory=list)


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
    def errors(self):
        return [r for r in self.rows if r.action == "error"]


def _cell(row, index):
    if index is None or index >= len(row):
        return ""
    return row[index].strip()


def plan_import(competition, table, columns, *, series=None, create_series=False):
    """What importing ``table`` (rows after the header) would do.

    ``columns`` maps fields to column indexes. Without a series column all
    rows go to ``series``."""
    existing = {s.name.casefold(): s for s in competition.series.all()}
    patrols = {}
    for p in Patrol.objects.filter(series__competition=competition):
        patrols.setdefault(p.series_id, []).append(p)
    rows, new_series, seen = [], [], set()
    for line, cells in enumerate(table, start=2):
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
            try:
                row.number = int(float(number_text.replace(",", ".")))
            except ValueError:
                row.action, row.error = "error", _("The number is not a whole number.")
                continue
        identity = row.number if row.number is not None else row.name.casefold()
        key = (series_name.casefold(), identity)
        if key in seen:
            row.action, row.error = "error", _("The same patrol is twice in the file.")
            continue
        seen.add(key)
        candidates = patrols.get(target.pk, []) if target else []
        if row.number is not None:
            row.patrol = next((p for p in candidates if p.number == row.number), None)
        else:
            row.patrol = next(
                (p for p in candidates if p.name.casefold() == row.name.casefold()), None
            )
        if row.patrol is None:
            row.action = "create"
            continue
        row.changes = [
            name
            for name in ("name", "group", "district")
            if getattr(row, name) and getattr(row, name) != getattr(row.patrol, name)
        ]
        row.action = "update" if row.changes else "same"
    return Plan(rows=rows, new_series=new_series)


def apply_import(competition, plan):
    """Create and update the patrols of ``plan``; rows with errors are skipped."""
    with transaction.atomic():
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
                for name in row.changes:
                    setattr(row.patrol, name, getattr(row, name))
                row.patrol.save(update_fields=row.changes)
            elif row.action == "create":
                target = series[row.series_name.casefold()]
                number = row.number
                if number is None:
                    if target.pk not in next_number:
                        top = target.patrols.aggregate(m=Max("number"))["m"] or 0
                        next_number[target.pk] = top + 1
                    number = next_number[target.pk]
                    next_number[target.pk] += 1
                elif target.patrols.filter(number=number).exists():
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
