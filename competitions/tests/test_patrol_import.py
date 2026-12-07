"""Importing patrols from a registration list (CSV or Excel)."""

import io
import zipfile
from xml.sax.saxutils import escape

import pytest
from django.contrib.messages import get_messages
from django.core.files.uploadedfile import SimpleUploadedFile
from django.urls import reverse

from competitions.models import Patrol, Role, Series
from competitions.patrol_import import FIELDS, guess_columns, header_row
from competitions.spreadsheet import SpreadsheetError, csv_table, detect_csv, xlsx_table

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
    table = xlsx_table(xlsx(KUKSA))
    assert table[0] == ["Ilmoittautuneet vartiot"]
    assert table[1] == []  # empty rows are kept: row numbers match the file
    assert table[2] == ["Sarja", "Numero", "Vartion nimi", "Lippukunta", "Piiri"]
    assert table[4] == ["Seikkailijat", "102", "Haukat", "Erämiehet", "HP"]
    assert xlsx_table(xlsx([["a", None, "c"]], inline=True)) == [["a", "", "c"]]
    for data in (b"\xd0\xcf\x11\xe0 old excel", b"PK\x03\x04 broken"):
        with pytest.raises(SpreadsheetError):
            xlsx_table(data)


def read_csv(data, **options):
    return csv_table(data, **(detect_csv(data) | options))


def test_reads_csv_with_detected_settings():
    data = "﻿Sarja;Nimi\n\nSudet;Kotkat\n\n".encode()
    assert detect_csv(data) == {"encoding": "utf-8", "delimiter": "semicolon", "quote": "double"}
    assert read_csv(data) == [["Sarja", "Nimi"], [], ["Sudet", "Kotkat"]]
    assert read_csv(b"a,b\n1,2\n") == [["a", "b"], ["1", "2"]]
    # the title row has no separators: the following rows decide
    assert detect_csv(b"Title\nA\tB\tC\n1\t2\t3\n")["delimiter"] == "tab"
    windows = "Nimi;Lpk\nPöllöt;Erämiehet\n".encode("cp1252")
    assert detect_csv(windows)["encoding"] == "cp1252"
    assert read_csv(windows)[1] == ["Pöllöt", "Erämiehet"]
    unicode_text = "Nimi\tLpk\nPöllöt\tErämiehet\n".encode("utf-16")
    assert detect_csv(unicode_text)["encoding"] == "utf-16"
    assert read_csv(unicode_text)[1] == ["Pöllöt", "Erämiehet"]


def test_reads_csv_with_chosen_settings():
    data = b"Nimi|Lpk\n'Kotkat | Haukat'|\"Kolohonka\"\n"
    assert read_csv(data, delimiter="pipe", quote="single") == [
        ["Nimi", "Lpk"],
        ["Kotkat | Haukat", '"Kolohonka"'],
    ]
    assert read_csv(b'a "b" c\n', delimiter="space", quote="none") == [["a", '"b"', "c"]]
    assert read_csv(b'"a;b";c\n') == [["a;b", "c"]]
    with pytest.raises(SpreadsheetError):
        read_csv("Pöllöt".encode("cp1252"), encoding="utf-8")


def test_guesses_the_header_row_and_columns():
    table = xlsx_table(xlsx(KUKSA))
    assert header_row(table) == 2
    assert guess_columns(table[2]) == {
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
    if isinstance(data, str):
        data, name = data.encode(), "vartiot.csv"
    url = reverse("competitions:patrol_import", kwargs={"slug": competition.slug})
    return client.post(url, {"file": SimpleUploadedFile(name, data)})


def columns_url(competition):
    return reverse("competitions:patrol_import_columns", kwargs={"slug": competition.slug})


MAPPING = {"series": "0", "number": "1", "name": "2", "group": "3", "district": "4", "skip": "3"}
CSV = {"encoding": "utf-8", "delimiter": "semicolon", "quote": "double", "skip": "1"}
CSV_MAPPING = CSV | {"series": "0", "number": "1", "name": "2", "group": "3", "district": "4"}
HEADER = "Sarja;Numero;Vartion nimi;Lippukunta;Piiri\n"
BATCH_1 = HEADER + "Seikkailijat;101;Kotkat;Kolohonka;LSP\nSeikkailijat;102;Haukat;Erämiehet;HP\n"


def preview(client, competition, form):
    """The page after "Show what will be imported"."""
    return client.post(columns_url(competition), form | {"preview": "1"})


def confirm(client, competition, form):
    """Preview, then import with the same choices. The import's messages."""
    page = preview(client, competition, form)
    assert page.context["plan"] is not None, page.context["form"].errors
    extra = {"confirm": "1", "previewed": page.context["choices"]}
    response = client.post(columns_url(competition), form | extra)
    assert response.status_code == 302
    return [str(m) for m in get_messages(response.wsgi_request)]


def test_import_with_preview_then_confirm(organiser, competition):
    response = upload(organiser, competition, xlsx(KUKSA))
    assert response.status_code == 302 and response.url == columns_url(competition)
    page = organiser.get(columns_url(competition))
    assert page.context["format_form"].initial == {"skip": 3}  # title, empty and header row
    assert list(page.context["format_form"].fields) == ["skip"]  # no CSV settings for Excel
    assert page.context["form"].initial == {
        "series": 0,
        "number": 1,
        "name": 2,
        "group": 3,
        "district": 4,
    }
    plan = preview(organiser, competition, MAPPING).context["plan"]
    assert [(r.line, r.action) for r in plan.rows] == [(4, "create"), (5, "create"), (6, "error")]
    assert "Tarpojat" in plan.rows[2].error
    assert not Patrol.objects.exists()  # nothing saved before confirming

    confirm(organiser, competition, MAPPING | {"create_series": "on"})
    patrols = Patrol.objects.order_by("number")
    assert [(p.series.name, p.number, p.name, p.group, p.district) for p in patrols] == [
        ("Seikkailijat", 101, "Kotkat", "Kolohonka", "LSP"),
        ("Seikkailijat", 102, "Haukat", "Erämiehet", "HP"),
        ("Tarpojat", 201, "Ketut", "Kolohonka", "LSP"),
    ]
    assert list(competition.series.values_list("name", flat=True)) == ["Seikkailijat", "Tarpojat"]


def test_importing_needs_the_previewed_choices(organiser, competition):
    upload(organiser, competition, BATCH_1)
    page = preview(organiser, competition, CSV_MAPPING)
    changed = CSV_MAPPING | {"name": "3", "group": "2"}
    extra = {"confirm": "1", "previewed": page.context["choices"]}
    response = organiser.post(columns_url(competition), changed | extra)
    assert response.status_code == 200  # the new preview is shown instead
    assert response.context["plan"].rows[0].name == "Kolohonka"
    assert not Patrol.objects.exists()


def test_csv_settings_are_detected_and_can_be_changed(organiser, competition):
    data = "Ilmoittautuneet, syksy\nSarja,Numero,Vartion nimi\nSeikkailijat,1,'Kotkat, Haukat'\n"
    upload(organiser, competition, data)
    page = organiser.get(columns_url(competition))
    assert page.context["format_form"].initial == {
        "encoding": "utf-8",
        "delimiter": "comma",
        "quote": "double",
        "skip": 2,
    }
    assert page.context["form"].initial == {"series": 0, "number": 1, "name": 2}
    assert [(r["line"], r["kind"]) for r in page.context["preview"]] == [
        (1, "skipped"),
        (2, "header"),
        (3, ""),
    ]
    assert page.context["letters"] == ["A", "B", "C", "D"]  # the quote splits the name

    settings = {"encoding": "utf-8", "delimiter": "comma", "quote": "single", "skip": "2"}
    # other settings than the page was made with: the columns are guessed again, nothing planned
    stale = settings | {"name": "0", "target": str(competition.series.get().pk)}
    page = organiser.post(
        columns_url(competition), stale | {"preview": "1", "read_as": "utf-8:comma:double:2"}
    )
    assert page.context["plan"] is None
    assert page.context["letters"] == ["A", "B", "C"]
    assert page.context["form"].initial["name"] == 2
    assert page.context["read_as"] == "utf-8:comma:single:2"

    form = settings | {"series": "0", "number": "1", "name": "2", "read_as": "utf-8:comma:single:2"}
    confirm(organiser, competition, form)
    assert Patrol.objects.get().name == "Kotkat, Haukat"


def test_rows_to_skip(organiser, competition):
    series = competition.series.get()
    upload(organiser, competition, "Kotkat;Kolohonka\nHaukat;Erämiehet\n")
    page = organiser.get(columns_url(competition))
    assert page.context["format_form"].initial["skip"] == 1  # a header row is assumed
    # no header row: nothing skipped, columns named by letter only
    form = CSV | {"skip": "0", "name": "0", "group": "1", "target": str(series.pk)}
    page = organiser.post(columns_url(competition), form | {"reread": "1"})
    assert page.context["plan"] is None
    assert page.context["form"].initial["name"] == "0"  # no headers to guess from: kept
    assert page.context["form"].fields["name"].choices[1] == ("0", "A")
    plan = preview(organiser, competition, form | {"read_as": page.context["read_as"]})
    assert [(r.line, r.name) for r in plan.context["plan"].rows] == [(1, "Kotkat"), (2, "Haukat")]
    too_many = preview(organiser, competition, form | {"skip": "2"})
    assert too_many.context["plan"] is None
    assert "skip" in too_many.context["format_form"].errors


def test_wrong_encoding_is_reported(organiser, competition):
    upload(organiser, competition, "Nimi;Lpk\nPöllöt;Erämiehet\n".encode("cp1252"), "list.csv")
    page = organiser.get(columns_url(competition))
    assert page.context["format_form"].initial["encoding"] == "cp1252"
    form = CSV | {"name": "0", "reread": "1"}
    page = organiser.post(columns_url(competition), form)
    assert page.context["format_form"].non_field_errors()
    assert page.context["preview"][1]["cells"] == ["Pöllöt", "Erämiehet"]  # as detected


def test_second_batch_skips_duplicates_and_reports_conflicts(organiser, competition):
    upload(organiser, competition, BATCH_1)
    notices = confirm(organiser, competition, CSV_MAPPING)
    assert len(notices) == 1 and "2" in notices[0]

    batch_2 = (
        HEADER
        + "Seikkailijat;101;Kotkat;Kolohonka;LSP\n"  # the same: skipped
        + "Seikkailijat;102;Haukat II;;Uusimaa\n"  # differs: the file wins, an empty cell doesn't
        + "Seikkailijat;103;Pöllöt;Kolohonka;LSP\n"
    )
    upload(organiser, competition, batch_2)
    page = preview(organiser, competition, CSV_MAPPING)
    plan = page.context["plan"]
    assert [r.action for r in plan.rows] == ["same", "update", "create"]
    assert [(c.field, c.old, c.new) for c in plan.rows[1].changes] == [
        ("name", "Haukat", "Haukat II"),
        ("district", "HP", "Uusimaa"),
    ]
    assert (plan.created, plan.updated, plan.skipped) == (1, 1, 1)
    assert "Haukat → Haukat II" in page.content.decode()

    notices = confirm(organiser, competition, CSV_MAPPING)
    assert len(notices) == 2
    assert (
        "102" in notices[1] and "Haukat → Haukat II" in notices[1] and "HP → Uusimaa" in notices[1]
    )
    patrols = Patrol.objects.order_by("number").values_list("number", "name", "group", "district")
    assert list(patrols) == [
        (101, "Kotkat", "Kolohonka", "LSP"),
        (102, "Haukat II", "Erämiehet", "Uusimaa"),
        (103, "Pöllöt", "Kolohonka", "LSP"),
    ]


def test_repeats_and_conflicts_inside_a_file(organiser, competition):
    data = (
        HEADER
        + "Seikkailijat;1;Kotkat;Kolohonka;LSP\n"
        + "Seikkailijat;1;Kotkat;Kolohonka;\n"  # nothing new: skipped
        + "Seikkailijat;2;Haukat;Erämiehet;HP\n"
        + "\n"
        + "Seikkailijat;2;Haukat II;;HP\n"  # differs: the later row wins
    )
    upload(organiser, competition, data)
    plan = preview(organiser, competition, CSV_MAPPING).context["plan"]
    assert [(r.line, r.action) for r in plan.rows] == [
        (2, "create"),
        (3, "repeat"),
        (4, "repeat"),
        (6, "create"),
    ]
    assert "2" in plan.rows[1].notes[0]
    assert "6" in plan.rows[2].notes[0]
    assert "4" in plan.rows[3].notes[0] and "Haukat" in plan.rows[3].notes[0]
    assert [r.line for r in plan.conflicts] == [6]
    notices = confirm(organiser, competition, CSV_MAPPING)
    assert len(notices) == 2 and "Haukat II" in notices[1]
    assert list(Patrol.objects.values_list("number", "name", "group")) == [
        (1, "Kotkat", "Kolohonka"),
        (2, "Haukat II", "Erämiehet"),
    ]


def test_number_used_in_another_series_is_noted(organiser, competition):
    other = Series.objects.create(competition=competition, name="Tarpojat", position=2)
    Patrol.objects.create(series=other, number=101, name="Ketut")
    upload(organiser, competition, BATCH_1)
    plan = preview(organiser, competition, CSV_MAPPING).context["plan"]
    assert plan.rows[0].action == "create"
    assert "Tarpojat" in plan.rows[0].notes[0] and "Ketut" in plan.rows[0].notes[0]
    assert not plan.rows[1].notes
    notices = confirm(organiser, competition, CSV_MAPPING)
    assert len(notices) == 2 and "Tarpojat" in notices[1]
    assert Patrol.objects.filter(number=101).count() == 2  # the other series' patrol stays


def paste(client, competition, text, **extra):
    url = reverse("competitions:patrol_import", kwargs={"slug": competition.slug})
    return client.post(url, {"text": text} | extra)


def test_rows_pasted_from_a_spreadsheet(organiser, competition):
    # as Excel copies cells: tabs, CRLF, and quotes around a cell with a line break
    text = (
        "Sarja\tNumero\tVartion nimi\tLippukunta\tPiiri\r\n"
        "Seikkailijat\t101\tKotkat\tKolohonka\tLSP\r\n"
        'Seikkailijat\t102\t"Haukat\nja pöllöt"\tErämiehet; Espoo\tHP\r\n'
    )
    response = paste(organiser, competition, text)
    assert response.status_code == 302
    page = organiser.get(columns_url(competition))
    assert page.context["format_form"].initial["delimiter"] == "tab"
    assert list(page.context["format_form"].fields) == ["delimiter", "quote", "skip"]
    assert page.context["form"].initial == dict(zip(FIELDS, range(5), strict=True))
    form = {"delimiter": "tab", "quote": "double", "skip": "1"}
    form |= {"series": "0", "number": "1", "name": "2", "group": "3", "district": "4"}
    confirm(organiser, competition, form)
    assert list(Patrol.objects.values_list("number", "name", "group")) == [
        (101, "Kotkat", "Kolohonka"),
        (102, "Haukat\nja pöllöt", "Erämiehet; Espoo"),
    ]
    # a second batch pasted without a header row
    paste(organiser, competition, "Seikkailijat\t101\tKotkat\nSeikkailijat\t103\tKetut\n")
    form = {"delimiter": "tab", "quote": "double", "skip": "0"}
    form |= {"series": "0", "number": "1", "name": "2"}
    plan = preview(organiser, competition, form).context["plan"]
    assert [r.action for r in plan.rows] == ["same", "create"]


def test_a_file_or_pasted_rows_not_both_or_neither(organiser, competition):
    for response in (
        paste(organiser, competition, "  \n"),
        paste(organiser, competition, "Kotkat", file=SimpleUploadedFile("a.csv", b"Nimi\nKotkat")),
    ):
        assert response.status_code == 200 and response.context["form"].non_field_errors()


def test_one_series_and_no_numbers(organiser, competition):
    series = competition.series.get()
    Patrol.objects.create(series=series, number=5, name="Old")
    upload(organiser, competition, "Vartio;Lpk\nKotkat;Kolohonka\nHaukat;\n;tyhjä\nold;Uusi lpk\n")
    form = CSV | {"name": "0", "group": "1", "target": str(series.pk)}
    plan = preview(organiser, competition, form).context["plan"]
    assert [r.action for r in plan.rows] == ["create", "create", "error", "update"]
    confirm(organiser, competition, form)
    assert list(series.patrols.values_list("number", "name", "group")) == [
        (5, "old", "Uusi lpk"),  # matched by name; the file's spelling wins
        (6, "Kotkat", "Kolohonka"),
        (7, "Haukat", ""),
    ]


def test_mapping_must_be_complete(organiser, competition):
    upload(organiser, competition, xlsx(KUKSA))
    response = preview(organiser, competition, {"name": "2", "skip": "3"})
    assert response.context["plan"] is None
    assert "target" in response.context["form"].errors
    twice = MAPPING | {"group": "2"}
    assert preview(organiser, competition, twice).context["form"].non_field_errors()


def test_bad_rows_and_files(organiser, competition):
    rows = [
        ["Sarja", "Nro", "Nimi"],
        ["Seikkailijat", "x", "Kotkat"],
        ["Seikkailijat", 1, "Haukat"],
        ["Seikkailijat", None, "Pöllöt"],
    ]
    upload(organiser, competition, xlsx(rows))
    form = {"series": "0", "number": "1", "name": "2", "skip": "1"}
    plan = preview(organiser, competition, form).context["plan"]
    assert [r.action for r in plan.rows] == ["error", "create", "error"]
    for data, name in ((b"not a spreadsheet", "list.xls"), (b"", "list.csv")):
        response = upload(organiser, competition, data, name)
        assert response.status_code == 200 and response.context["form"].errors


def test_only_organisers_import(client, competition, member):
    client.force_login(member(Role.JUDGE))
    url = reverse("competitions:patrol_import", kwargs={"slug": competition.slug})
    assert client.get(url).status_code == 403
    assert client.get(columns_url(competition)).status_code == 403


def test_excel_numbers_are_read_exactly_and_huge_columns_are_ignored():
    data = xlsx([["Sarja", 9007199254740993, 12.0, 12.5]])
    assert xlsx_table(data) == [["Sarja", "9007199254740993", "12", "12.5"]]
    # one cell far to the right must not make a list of billions of cells
    with zipfile.ZipFile(io.BytesIO(data)) as z:
        parts = {name: z.read(name) for name in z.namelist()}
    parts["xl/worksheets/data.xml"] = parts["xl/worksheets/data.xml"].replace(
        b'r="D1"', b'r="ZZZZZZZ1"'
    )
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as z:
        for name, content in parts.items():
            z.writestr(name, content)
    assert xlsx_table(buffer.getvalue()) == [["Sarja", "9007199254740993", "12"]]


@pytest.mark.parametrize(
    ("typed", "number"),
    [("12", 12), ("12.0", 12), ("12,0", 12), ("12.7", None), ("1e400", None), ("inf", None)],
)
def test_patrol_numbers_must_be_whole_numbers(organiser, competition, typed, number):
    """Read with float, 12.7 became patrol 12 and 1e400 crashed the preview."""
    upload(organiser, competition, HEADER + f"Seikkailijat;{typed};Kotkat;Kolohonka;LSP\n")
    plan = preview(organiser, competition, CSV_MAPPING | {"create_series": "on"}).context["plan"]
    [row] = plan.rows
    if number is None:
        assert row.action == "error"
    else:
        assert (row.action, row.number) == ("create", number)
