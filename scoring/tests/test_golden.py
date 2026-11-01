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
