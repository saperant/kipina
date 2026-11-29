from decimal import Decimal
from pathlib import Path

import pytest

from scoring.calculate import calculate_series
from scoring.legacy_xml import read
from scoring.trace import show, trace

DATA = Path(__file__).parent / "data" / "fixtures"


@pytest.mark.parametrize(
    "fixture", ["kisa_a", "interpoloi", "tehtavan_kaava", "aikavali_naapuriin"]
)
def test_trace_agrees_with_results(fixture):
    competition = read(DATA / f"{fixture}.xml.gz")
    for series in competition.series:
        result = calculate_series(competition, series)
        for row in result.rows[:3]:
            for index, task in enumerate(series.tasks):
                t = trace(competition, series, task, row.patrol)
                assert t.cell == row.cells[index]
                assert len(t.subtasks) == len(task.subtasks)


def test_trace_records_function_calls():
    competition = read(DATA / "interpoloi.xml.gz")
    series = competition.series[0]
    task = series.tasks[0]
    t = trace(competition, series, task, series.patrols[0])
    names = [s.function for s in t.steps]
    assert "interpoloi" in names
    assert "num" not in names
    assert any(s.depth > 0 for s in t.steps)


def test_show():
    assert show(Decimal("4.50")) == "4.50"
    assert show(Decimal("5.0")) == "5"
    assert show({str(i): Decimal(i) for i in range(20)}).endswith("… (+8)}")
    assert show(None) == "None"
