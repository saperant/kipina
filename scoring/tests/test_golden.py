"""The engine must reproduce legacy Kipa's results exactly.

Every legacy regression fixture and real competition is calculated and
compared with the results legacy Kipa itself produced (golden files). The
real competitions in ``legacy/kisat/`` (kept outside the repository) are
checked too when they are present.
"""

import time
from pathlib import Path

import pytest

from scoring import golden, legacy_xml

DATA = Path(__file__).parent / "data"
LEGACY = Path(__file__).resolve().parents[2] / "legacy" / "kisat"

CASES = [
    pytest.param(
        path, DATA / "golden" / path.name.replace(".xml.gz", ".json.gz"), id=path.name[:-7]
    )
    for path in sorted((DATA / "fixtures").glob("*.xml.gz"))
] + [
    pytest.param(path, LEGACY / "golden" / (path.stem + ".json"), id=path.stem)
    for path in sorted(LEGACY.glob("*.xml"))
    if (LEGACY / "golden" / (path.stem + ".json")).exists()
]


@pytest.mark.parametrize(("source", "expected"), CASES)
def test_results_match_legacy(source, expected):
    ours = golden.snapshot(legacy_xml.read(source))
    assert golden.differences(golden.load(expected), ours) == []


def test_all_fixtures_have_golden_results():
    fixtures = {p.name[:-7] for p in (DATA / "fixtures").glob("*.xml.gz")}
    results = {p.name[:-8] for p in (DATA / "golden").glob("*.json.gz")}
    assert fixtures == results
    assert len(fixtures) == 41


def test_large_competition_is_fast():
    competition = legacy_xml.read(DATA / "fixtures" / "kisa_b.xml.gz")
    started = time.perf_counter()
    golden.snapshot(competition)
    # Legacy Kipa needed ~17 s for this competition.
    assert time.perf_counter() - started < 5


def _expected_cases():
    for path in sorted((DATA / "fixtures").glob("*.xml.gz")):
        competition = legacy_xml.read(path)
        if competition.expected_results:
            yield pytest.param(path, id=path.name[:-7])


@pytest.mark.parametrize("source", list(_expected_cases()))
def test_human_confirmed_expected_results(source):
    """Legacy fixtures store expected scores confirmed by people (TestausTulos).

    Compared like legacy Kipa's own test: as decimals when numeric, else as text.
    """
    from decimal import Decimal, InvalidOperation

    from scoring.calculate import calculate_series

    competition = legacy_xml.read(source)
    cells = {}
    for series in competition.series:
        result = calculate_series(competition, series)
        for row in result.rows:
            for task, value in zip(series.tasks, row.cells, strict=True):
                cells[(row.patrol.id, task.id)] = value
    checked = 0
    for expected in competition.expected_results:
        key = (expected.patrol_id, expected.task_id)
        if key not in cells:
            continue
        actual = cells[key]
        try:
            assert actual == Decimal(expected.points), key
        except InvalidOperation:
            assert str(actual) == expected.points, key
        checked += 1
    assert checked
