"""Compare calculated results with golden results produced by legacy Kipa.

Golden format (one file per competition)::

    {"source": "kide25.xml",
     "series": [{"name": "Oranssi", "max_total": 60,
                 "tasks": [{"jarjestysnro": 1, "name": "…", …}],
                 "rows": [{"group": "mukana", "placement": 1, "tie": false,
                           "nro": 101, "name": "…", "total": "45.3",
                           "cells": ["6.3", "S", …]}]}]}

Values are exactly what legacy Kipa displays: ``format(Decimal, "f")`` for
numbers and ``str()`` for everything else.
"""

import gzip
import json
from decimal import Decimal
from pathlib import Path

from .calculate import calculate_series


def display(value):
    if isinstance(value, Decimal):
        return format(value, "f")
    return str(value)


def load(path):
    path = Path(path)
    data = path.read_bytes()
    if path.suffix == ".gz":
        data = gzip.decompress(data)
    return json.loads(data)


def series_snapshot(result):
    return {
        "name": result.series.name,
        "max_total": result.max_total,
        "tasks": [
            {
                "jarjestysnro": t.number,
                "name": t.name,
                "lyhenne": t.short_name,
                "maksimipisteet": t.max_points,
                "tarkistettu": t.verified,
            }
            for t in result.series.tasks
        ],
        "rows": [
            {
                "group": row.group,
                "placement": row.placement,
                "tie": row.tie,
                "nro": row.patrol.number,
                "name": row.patrol.name,
                "total": display(row.total),
                "cells": [display(c) for c in row.cells],
            }
            for row in result.rows
        ],
    }


def snapshot(competition):
    return {
        "series": [series_snapshot(calculate_series(competition, s)) for s in competition.series]
    }


def differences(golden, ours, limit=50):
    """Human-readable differences between two snapshots (empty if equal)."""
    diffs = []

    def add(text):
        if len(diffs) < limit:
            diffs.append(text)

    golden_series = golden["series"]
    our_series = ours["series"]
    if [s["name"] for s in golden_series] != [s["name"] for s in our_series]:
        names = ([s["name"] for s in golden_series], [s["name"] for s in our_series])
        add(f"series differ: {names[0]} vs {names[1]}")
        return diffs
    for g, o in zip(golden_series, our_series, strict=True):
        where = f"[{g['name']}]"
        if g["max_total"] != o["max_total"]:
            add(f"{where} max_total {g['max_total']} != {o['max_total']}")
        g_tasks = [t["name"] for t in g["tasks"]]
        o_tasks = [t["name"] for t in o["tasks"]]
        if g_tasks != o_tasks:
            add(f"{where} task order {g_tasks} != {o_tasks}")
            continue
        if len(g["rows"]) != len(o["rows"]):
            add(f"{where} {len(g['rows'])} rows != {len(o['rows'])}")
        for gr, orow in zip(g["rows"], o["rows"], strict=False):
            who = f"{where} #{gr['placement']} patrol {gr['nro']}"
            for key in ("nro", "group", "tie", "total"):
                if gr[key] != orow[key]:
                    add(f"{who}: {key} {gr[key]!r} != {orow[key]!r} (ours: patrol {orow['nro']})")
            if gr["nro"] == orow["nro"]:
                for i, (gc, oc) in enumerate(zip(gr["cells"], orow["cells"], strict=True)):
                    if gc != oc:
                        add(f"{who} task {g_tasks[i]!r}: {gc!r} != {oc!r}")
    return diffs
