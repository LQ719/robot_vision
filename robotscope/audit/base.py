"""Read-only audit utilities. Only derived, non-identifying evidence goes under docs."""

import csv
import hashlib
import json
import os
import sqlite3
from contextlib import closing
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "docs/audit"
OUT.mkdir(exist_ok=True)
TMP = Path(os.getenv("AU", "/tmp/rs-audit"))
DB = ROOT / "data/v3-acceptance-20261213"
DBS = [
    *sorted(DB.glob("*.sqlite")),
    ROOT / "data/field.sqlite",
    ROOT / "data/selfcheck.sqlite",
]


def digest(p):
    with p.open("rb") as f:
        h = hashlib.sha256()
        for chunk in iter(lambda: f.read(1048576), b""):
            h.update(chunk)
        return h.hexdigest()


def read(p):
    # Snapshot files only. Refuse uncheckpointed WAL instead of silently ignoring it.
    wal = Path(str(p) + "-wal")
    if wal.exists() and wal.stat().st_size > 32:
        raise RuntimeError("请先提供一致的只读快照 " + p.name)
    c = sqlite3.connect(p.resolve().as_uri() + "?mode=ro&immutable=1", uri=True)
    c.row_factory = sqlite3.Row
    c.execute("PRAGMA query_only=ON")
    return closing(c)


def save(name, data):
    (OUT / name).write_text(
        json.dumps(data, ensure_ascii=False, indent=2, allow_nan=False) + "\n"
    )


def load(name):
    return json.loads((OUT / name).read_text())


def table(name, fields, rows):
    with (OUT / (name + ".tsv")).open("w", newline="") as f:
        w = csv.writer(f, delimiter="\t", lineterminator="\n")
        w.writerow(fields.split())
        for row in rows:
            w.writerow(
                [
                    "—" if x is None else str(x).replace("\t", " ").replace("\n", " ")
                    for x in row
                ]
            )


def rows(name):
    with (OUT / (name + ".tsv")).open() as f:
        return list(csv.reader(f, delimiter="\t"))[1:]


def get(obj, key):
    for k in key.split("."):
        if not isinstance(obj, dict):
            return None
        obj = obj.get(k)
    return obj


def pct(v, p):
    import math

    return sorted(v)[max(0, math.ceil(p * len(v) / 100) - 1)] if v else None


def compare(x, y):
    import math

    if type(x) in (int, float) and type(y) in (int, float):
        return math.isclose(x, y, rel_tol=1e-10, abs_tol=1e-8)
    return x == y
