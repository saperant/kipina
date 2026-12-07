"""Reading a table of rows from an uploaded Excel (.xlsx) or CSV file.

An .xlsx file is a zip of XML parts; only the first worksheet's cell values
are needed, so it is read with the standard library and defusedxml instead
of a spreadsheet library. CSV is read with the encoding, delimiter and quote
character given (as in a spreadsheet program's text import). Every cell
becomes text.
"""

import csv
import io
import re
import zipfile
from decimal import Decimal, DecimalException
from posixpath import join, normpath

from defusedxml import ElementTree
from django.utils.translation import gettext as _

MAIN = "{http://schemas.openxmlformats.org/spreadsheetml/2006/main}"
REL = "{http://schemas.openxmlformats.org/officeDocument/2006/relationships}"
PACKAGE_REL = "{http://schemas.openxmlformats.org/package/2006/relationships}"
MAX_PART = 50 * 1024 * 1024  # uncompressed bytes of one XML part (zip bombs)
MAX_ROWS = 5000


class SpreadsheetError(Exception):
    pass


TEXT_SUFFIXES = (".csv", ".tsv", ".txt")
ENCODINGS = {"utf-8": "utf-8-sig", "cp1252": "cp1252", "utf-16": "utf-16"}
DELIMITERS = {"semicolon": ";", "comma": ",", "tab": "\t", "space": " ", "pipe": "|"}
QUOTES = {"double": '"', "single": "'", "none": None}


def is_text(filename: str) -> bool:
    """Whether the file is delimited text (CSV), read with ``csv_table``."""
    return filename.lower().endswith(TEXT_SUFFIXES)


def xlsx_table(data: bytes) -> list[list[str]]:
    """The rows of the workbook's first sheet as lists of text."""
    if not zipfile.is_zipfile(io.BytesIO(data)):
        raise SpreadsheetError(
            _("Can't read the file. Save it as an Excel workbook (.xlsx) or as CSV.")
        )
    return _table(_xlsx_rows(data))


def csv_table(data: bytes, *, encoding, delimiter, quote) -> list[list[str]]:
    """The rows of a delimited text file. The options are keys of
    ``ENCODINGS``, ``DELIMITERS`` and ``QUOTES``; ``detect_csv`` guesses them."""
    try:
        # cp1252 has a few unused bytes; it is the fallback, so it never fails
        text = data.decode(ENCODINGS[encoding], "replace" if encoding == "cp1252" else "strict")
    except UnicodeError as exc:
        raise SpreadsheetError(_("The file is not in this character encoding.")) from exc
    quotechar = QUOTES[quote]
    reader = csv.reader(
        io.StringIO(text, newline=""),
        delimiter=DELIMITERS[delimiter],
        quotechar=quotechar,
        quoting=csv.QUOTE_MINIMAL if quotechar else csv.QUOTE_NONE,
    )
    try:
        return _table(reader)
    except csv.Error as exc:
        raise SpreadsheetError(_("Can't read the file with these settings.")) from exc


def detect_csv(data: bytes) -> dict:
    """The likely encoding, delimiter and quote character of a text file."""
    encoding = "utf-16" if data[:2] in (b"\xff\xfe", b"\xfe\xff") else "utf-8"
    try:
        text = data.decode(ENCODINGS[encoding])
    except UnicodeError:
        encoding = "cp1252"  # Excel's "CSV" on Windows
        text = data.decode("cp1252", errors="replace")
    start = "\n".join(text.splitlines()[:10])
    delimiter = max(("semicolon", "comma", "tab"), key=lambda name: start.count(DELIMITERS[name]))
    return {"encoding": encoding, "delimiter": delimiter, "quote": "double"}


def _table(rows):
    """Rows as stripped text with trailing blanks cut. Empty rows are kept
    (as ``[]``) so that row numbers match the file, except at the end."""
    table = []
    for row in rows:
        row = [cell.replace("\x00", "").strip() for cell in row]  # PostgreSQL can't store NUL
        while row and not row[-1]:
            row.pop()
        table.append(row)
        if len(table) > MAX_ROWS:
            raise SpreadsheetError(_("The file has too many rows."))
    while table and not table[-1]:
        table.pop()
    return table


def _xlsx_rows(data):
    try:
        archive = zipfile.ZipFile(io.BytesIO(data))

        def part(name):
            info = archive.getinfo(name)
            if info.file_size > MAX_PART:
                raise SpreadsheetError(_("The file is too large."))
            return ElementTree.fromstring(archive.read(info))

        names = set(archive.namelist())
        shared = []
        if "xl/sharedStrings.xml" in names:
            shared = [_text(si) for si in part("xl/sharedStrings.xml").iter(f"{MAIN}si")]
        sheet = part(_first_sheet(part, names))
    except (KeyError, zipfile.BadZipFile, ElementTree.ParseError) as exc:
        raise SpreadsheetError(_("Can't read the Excel file.")) from exc

    rows = []
    for row in sheet.iter(f"{MAIN}row"):
        # empty rows are left out of the file: keep the row numbers
        number = int(row.get("r")) if (row.get("r") or "").isdigit() else 0
        if number > MAX_ROWS:
            raise SpreadsheetError(_("The file has too many rows."))
        rows.extend([] for _ in range(number - 1 - len(rows)))
        cells = []
        for c in row.iter(f"{MAIN}c"):
            index = _column(c.get("r")) if c.get("r") else len(cells)
            if index >= MAX_COLUMNS:  # not a real sheet; would exhaust memory
                continue
            cells.extend([""] * (index - len(cells)))
            cells.append(_value(c, shared))
        rows.append(cells)
    return rows


def _first_sheet(part, names):
    workbook = part("xl/workbook.xml")
    sheet = next(workbook.iter(f"{MAIN}sheet"))
    rel_id = sheet.get(f"{REL}id")
    for rel in part("xl/_rels/workbook.xml.rels").iter(f"{PACKAGE_REL}Relationship"):
        if rel.get("Id") == rel_id:
            target = rel.get("Target")
            path = target.lstrip("/") if target.startswith("/") else join("xl", target)
            return normpath(path)
    if "xl/worksheets/sheet1.xml" in names:
        return "xl/worksheets/sheet1.xml"
    raise KeyError("worksheet")


def _text(element):
    """The text of a string item, without phonetic hints (<rPh>)."""
    parts = []
    for child in element:
        if child.tag == f"{MAIN}t":
            parts.append(child.text or "")
        elif child.tag == f"{MAIN}r":
            parts.extend(t.text or "" for t in child.iter(f"{MAIN}t"))
    return "".join(parts)


def _value(cell, shared):
    kind = cell.get("t")
    if kind == "inlineStr":
        inline = cell.find(f"{MAIN}is")
        return _text(inline) if inline is not None else ""
    v = cell.find(f"{MAIN}v")
    raw = v.text if v is not None and v.text is not None else ""
    if kind == "s":
        try:
            return shared[int(raw)]
        except (ValueError, IndexError):
            return ""
    if kind == "b":
        return "TRUE" if raw == "1" else "FALSE"
    if kind in (None, "n") and raw:
        try:
            number = Decimal(raw)
        except DecimalException:
            return raw
        # "12.0" → "12"; exact for any length (a float would change big numbers)
        if number.is_finite() and number == number.to_integral_value() and abs(number) < 10**18:
            return str(int(number))
        return raw
    return raw


#: Excel's column limit (XFD).
MAX_COLUMNS = 16384


def _column(reference):
    """0-based column of a cell reference such as "AB12"."""
    letters = re.match(r"[A-Z]+", reference.upper())
    index = 0
    for letter in letters.group(0) if letters else "A":
        index = index * 26 + ord(letter) - ord("A") + 1
    return index - 1
