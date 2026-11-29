"""The legacy test data carries no real-world identity (see data/README.md).

Patrols are "Vartio <number>", scout groups and districts letters, contact
details empty, and a competition is named after its file, without a date or
a place. A new fixture made from a real competition must be anonymised the
same way before it is added.
"""

import gzip
import json
import re
from pathlib import Path

import pytest
from defusedxml import ElementTree as ET

DATA = Path(__file__).parent / "data"
FIXTURES = sorted((DATA / "fixtures").glob("*.xml.gz"))
PATTERNS = {
    "nimi": r"Vartio \d+",
    "lippukunta": r"\s*|Lippukunta [A-Z]+",
    "piiri": r"\s*|Piiri [A-Z]+",
    "puhelinnro": r"",
    "sahkoposti": r"",
    "osoite": r"",
}


def objects(path, model):
    for obj in ET.fromstring(gzip.decompress(path.read_bytes())):
        if obj.get("model") == model:
            yield {field.get("name"): field.text or "" for field in obj}


@pytest.mark.parametrize("path", FIXTURES, ids=lambda p: p.name[:-7])
def test_fixture_is_anonymised(path):
    stem = path.name[:-7]
    for competition in objects(path, "tupa.kisa"):
        assert (competition["nimi"], competition["aika"], competition["paikka"]) == (stem, "", "")
    for patrol in objects(path, "tupa.vartio"):
        for name, pattern in PATTERNS.items():
            assert re.fullmatch(pattern, patrol[name]), (name, patrol[name])
    golden = json.loads(gzip.decompress((DATA / "golden" / f"{stem}.json.gz").read_bytes()))
    assert golden["source"] == f"{stem}.xml"
    for series in golden["series"]:
        for row in series["rows"]:
            assert row["name"] == f"Vartio {row['nro']}"
