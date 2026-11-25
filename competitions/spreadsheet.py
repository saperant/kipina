"""Reading a table of rows from an uploaded Excel (.xlsx) or CSV file.

An .xlsx file is a zip of XML parts; only the first worksheet's cell values
are needed, so it is read with the standard library and defusedxml instead
of a spreadsheet library. Every cell becomes text; empty rows are dropped.
"""

import csv
import io
import re
import zipfile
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


def read_table(data: bytes, filename: str) -> list[list[str]]:
    """The rows of the file's first sheet as lists of text (trailing blanks cut)."""
    if filename.lower().endswith(".csv"):
        rows = _csv_rows(data)
    elif zipfile.is_zipfile(io.BytesIO(data)):
        rows = _xlsx_rows(data)
    else:
        raise SpreadsheetError(
            _("Can't read the file. Save it as an Excel workbook (.xlsx) or as CSV.")
        )
    table = []
    for row in rows:
        row = [cell.strip() for cell in row]
        while row and not row[-1]:
            row.pop()
        if row:
            table.append(row)
        if len(table) > MAX_ROWS:
            raise SpreadsheetError(_("The file has too many rows."))
    return table


def _csv_rows(data):
    try:
        text = data.decode("utf-8-sig")
    except UnicodeDecodeError:
        text = data.decode("cp1252", errors="replace")  # Excel's "CSV" on Windows
    first = text.split("\n", 1)[0]
    delimiter = max(";,\t", key=first.count)
    return list(csv.reader(io.StringIO(text), delimiter=delimiter))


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
        cells = []
        for c in row.iter(f"{MAIN}c"):
            index = _column(c.get("r")) if c.get("r") else len(cells)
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
            number = float(raw)
        except ValueError:
            return raw
        return str(int(number)) if number.is_integer() else raw
    return raw


def _column(reference):
    """0-based column of a cell reference such as "AB12"."""
    letters = re.match(r"[A-Z]+", reference.upper())
    index = 0
    for letter in letters.group(0) if letters else "A":
        index = index * 26 + ord(letter) - ord("A") + 1
    return index - 1
