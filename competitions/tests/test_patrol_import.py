"""Importing patrols from a registration list (Excel or CSV)."""

import io
import zipfile
from xml.sax.saxutils import escape

import pytest
from django.core.files.uploadedfile import SimpleUploadedFile
from django.urls import reverse

from competitions.models import Patrol, Role, Series
from competitions.patrol_import import guess_columns, header_row
from competitions.spreadsheet import SpreadsheetError, read_table

pytestmark = pytest.mark.django_db


def xlsx(rows, *, inline=False):
    """A minimal .xlsx workbook as Excel writes it: text cells as shared
    strings (or inline strings), numbers as numbers."""
    shared, sheet_rows = [], []
    for r, row in enumerate(rows, start=1):
        cells = []
        for c, value in enumerate(row):
            if value is None:
                continue
            ref = f"{chr(ord('A') + c)}{r}"
            if isinstance(value, int | float):
                cells.append(f'<c r="{ref}"><v>{value}</v></c>')
            elif inline:
                cells.append(f'<c r="{ref}" t="inlineStr"><is><t>{escape(value)}</t></is></c>')
            else:
                shared.append(value)
                cells.append(f'<c r="{ref}" t="s"><v>{len(shared) - 1}</v></c>')
        sheet_rows.append(f'<row r="{r}">{"".join(cells)}</row>')
    main = "http://schemas.openxmlformats.org/spreadsheetml/2006/main"
    rel = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as z:
        z.writestr(
            "xl/workbook.xml",
            f'<workbook xmlns="{main}" xmlns:r="{rel}"><sheets>'
            '<sheet name="Ilmoittautuneet" sheetId="1" r:id="rId1"/></sheets></workbook>',
        )
        z.writestr(
            "xl/_rels/workbook.xml.rels",
            '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
            f'<Relationship Id="rId1" Type="{rel}/worksheet" Target="worksheets/data.xml"/>'
            "</Relationships>",
        )
        z.writestr(
            "xl/worksheets/data.xml",
            f'<worksheet xmlns="{main}"><sheetData>{"".join(sheet_rows)}</sheetData></worksheet>',
        )
        items = "".join(
            # one shared string as rich text runs, like Excel writes formatted text
            f"<si><r><t>{escape(s[:2])}</t></r><r><t>{escape(s[2:])}</t></r></si>"
            if i == 0
            else f"<si><t>{escape(s)}</t></si>"
            for i, s in enumerate(shared)
        )
        z.writestr("xl/sharedStrings.xml", f'<sst xmlns="{main}">{items}</sst>')
    return buffer.getvalue()


KUKSA = [
    ["Ilmoittautuneet vartiot", None, None, None, None],
    [None],
    ["Sarja", "Numero", "Vartion nimi", "Lippukunta", "Piiri"],
    ["Seikkailijat", 101, "Kotkat", "Kolohonka", "LSP"],
    ["Seikkailijat", 102.0, "Haukat", "Erämiehet", "HP"],
    ["Tarpojat", 201, "Ketut", "Kolohonka", "LSP"],
]


def test_reads_an_excel_workbook():
    table = read_table(xlsx(KUKSA), "vartiot.xlsx")
    assert table[0] == ["Ilmoittautuneet vartiot"]
    assert table[1] == ["Sarja", "Numero", "Vartion nimi", "Lippukunta", "Piiri"]
    assert table[3] == ["Seikkailijat", "102", "Haukat", "Erämiehet", "HP"]
    sparse = read_table(xlsx([["a", None, "c"]], inline=True), "x.xlsx")
    assert sparse == [["a", "", "c"]]


def test_reads_csv_and_refuses_other_files():
    data = "﻿Sarja;Nimi\nSudet;Kotkat\n".encode()
    assert read_table(data, "list.csv") == [["Sarja", "Nimi"], ["Sudet", "Kotkat"]]
    assert read_table(b"a,b\n1,2\n", "list.csv") == [["a", "b"], ["1", "2"]]
    with pytest.raises(SpreadsheetError):
        read_table(b"\xd0\xcf\x11\xe0 old excel", "list.xls")
    with pytest.raises(SpreadsheetError):
        read_table(b"PK\x03\x04 broken", "list.xlsx")


def test_guesses_the_header_row_and_columns():
    table = read_table(xlsx(KUKSA), "vartiot.xlsx")
    assert header_row(table) == 1
    assert guess_columns(table[1]) == {
        "series": 0,
        "number": 1,
        "name": 2,
        "group": 3,
        "district": 4,
    }


@pytest.fixture
def organiser(client, competition, member):
    client.force_login(member(Role.ORGANISER))
    Series.objects.create(competition=competition, name="Seikkailijat", position=1)
    return client


def upload(client, competition, data, name="vartiot.xlsx"):
    url = reverse("competitions:patrol_import", kwargs={"slug": competition.slug})
    return client.post(url, {"file": SimpleUploadedFile(name, data)})


def columns_url(competition):
    return reverse("competitions:patrol_import_columns", kwargs={"slug": competition.slug})


MAPPING = {"series": "0", "number": "1", "name": "2", "group": "3", "district": "4"}


def test_import_with_preview_then_confirm(organiser, competition):
    response = upload(organiser, competition, xlsx(KUKSA))
    assert response.status_code == 302 and response.url == columns_url(competition)
    page = organiser.get(columns_url(competition))
    assert page.context["form"].initial == {
        "series": 0,
        "number": 1,
        "name": 2,
        "group": 3,
        "district": 4,
    }
    preview = organiser.post(columns_url(competition), MAPPING | {"preview": "1"})
    plan = preview.context["plan"]
    assert [r.action for r in plan.rows] == ["create", "create", "error"]
    assert "Tarpojat" in plan.rows[2].error
    assert not Patrol.objects.exists()  # nothing saved before confirming

    organiser.post(columns_url(competition), MAPPING | {"create_series": "on", "confirm": "1"})
    patrols = Patrol.objects.order_by("number")
    assert [(p.series.name, p.number, p.name, p.group, p.district) for p in patrols] == [
        ("Seikkailijat", 101, "Kotkat", "Kolohonka", "LSP"),
        ("Seikkailijat", 102, "Haukat", "Erämiehet", "HP"),
        ("Tarpojat", 201, "Ketut", "Kolohonka", "LSP"),
    ]
    assert list(competition.series.values_list("name", flat=True)) == ["Seikkailijat", "Tarpojat"]


def test_importing_again_updates_by_number(organiser, competition):
    upload(organiser, competition, xlsx(KUKSA))
    organiser.post(columns_url(competition), MAPPING | {"create_series": "on", "confirm": "1"})
    changed = [row[:] for row in KUKSA]
    changed[4][2] = "Haukat II"
    changed.append(["Seikkailijat", 103, "Pöllöt", "Kolohonka", "LSP"])
    upload(organiser, competition, xlsx(changed))
    plan = organiser.post(columns_url(competition), MAPPING | {"preview": "1"}).context["plan"]
    assert [r.action for r in plan.rows] == ["same", "update", "same", "create"]
    assert plan.rows[1].changes == ["name"]
    organiser.post(columns_url(competition), MAPPING | {"confirm": "1"})
    assert Patrol.objects.get(number=102).name == "Haukat II"
    assert Patrol.objects.count() == 4


def test_one_series_and_no_numbers(organiser, competition):
    series = competition.series.get()
    Patrol.objects.create(series=series, number=5, name="Old")
    data = "Vartio;Lpk\nKotkat;Kolohonka\nHaukat;\n;tyhjä\nold;Uusi lpk\n".encode()
    upload(organiser, competition, data, "list.csv")
    form = {"name": "0", "group": "1", "target": str(series.pk)}
    plan = organiser.post(columns_url(competition), form | {"preview": "1"}).context["plan"]
    assert [r.action for r in plan.rows] == ["create", "create", "error", "update"]
    organiser.post(columns_url(competition), form | {"confirm": "1"})
    assert list(series.patrols.values_list("number", "name", "group")) == [
        (5, "old", "Uusi lpk"),  # matched by name; the file's spelling wins
        (6, "Kotkat", "Kolohonka"),
        (7, "Haukat", ""),
    ]


def test_mapping_must_be_complete(organiser, competition):
    upload(organiser, competition, xlsx(KUKSA))
    response = organiser.post(columns_url(competition), {"name": "2", "preview": "1"})
    assert response.context["plan"] is None
    assert "target" in response.context["form"].errors
    twice = MAPPING | {"group": "2"}
    assert organiser.post(columns_url(competition), twice).context["form"].non_field_errors()


def test_bad_rows_and_files(organiser, competition):
    rows = [
        ["Sarja", "Nro", "Nimi"],
        ["Seikkailijat", "x", "Kotkat"],
        ["Seikkailijat", 1, "Haukat"],
        ["Seikkailijat", 1, "Haukat again"],
    ]
    upload(organiser, competition, xlsx(rows))
    form = {"series": "0", "number": "1", "name": "2", "preview": "1"}
    plan = organiser.post(columns_url(competition), form).context["plan"]
    assert [r.action for r in plan.rows] == ["error", "create", "error"]
    response = upload(organiser, competition, b"not a spreadsheet", "list.xls")
    assert response.status_code == 200 and response.context["form"].errors


def test_only_organisers_import(client, competition, member):
    client.force_login(member(Role.JUDGE))
    url = reverse("competitions:patrol_import", kwargs={"slug": competition.slug})
    assert client.get(url).status_code == 403
    assert client.get(columns_url(competition)).status_code == 403
