"""Old/new edge fixtures and isolated timing tests. No robot topics."""

import importlib.util
import json
import os
import sqlite3
import subprocess
import sys
from contextlib import closing
from pathlib import Path
from tempfile import TemporaryDirectory

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT / "server"), str(ROOT)]
import profiler
from observations import measurements
from quality import qualify

import clock_quality


def net():
    links = [{"name": "lo", "rx_Bps": 5, "tx_Bps": 1}]

    def read(fn):
        result = fn({"network": {"interfaces": links}})
        return [result.get(k) for k in ("rx", "tx")]

    def js(mod):
        code = f"""import {{interfaceRate as read}} from {json.dumps(mod.as_uri())};
        console.log(JSON.stringify(['rx','tx'].map(k=>read({json.dumps(links)},k))));"""
        return json.loads(subprocess.check_output(["node", "--input-type=module", "-e", code]))

    with TemporaryDirectory() as tmp:
        a = Path(tmp) / "before.py"
        b = Path(tmp) / "before.mjs"
        for p, original in [(a, "server/observations.py"), (b, "dashboard/core/metrics.js")]:
            p.write_bytes(
                subprocess.check_output(
                    ["git", "show", "1fcf564:robotscope/" + original], cwd=ROOT
                )
            )
        spec = importlib.util.spec_from_file_location("before", a)
        m = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(m)
        old = read(m.measurements), js(b)
        current = read(measurements), js(ROOT / "dashboard/core/metrics.js")
        print("A25 loopback-only old Python/JS", old, "new", current)
        assert old == ([0, 0], [0, 0]) and current == ([None, None], [None, None])
        links.append({"name": "eth0", "rx_Bps": 0, "tx_Bps": 10})
        assert read(measurements) == js(ROOT / "dashboard/core/metrics.js") == [0, 10]
    print("A25 PASS")


def clock():
    event = {"boot": "first", "mono": 1_000_000, "wall": 30_000_000, "synced": False}
    assert clock_quality.latency(event, dict(event, wall=-9000000, mono=5_000_000))["ms"] == 4
    assert clock_quality.latency(event, dict(event, boot="second"))["ms"] is None
    assert clock_quality.latency(event, dict(event, mono=1))["ms"] is None
    ntp = dict(event, synced=True, offset_ms=2, error_ms=1)
    other = dict(ntp, boot="second", wall=38_000_000, offset_ms=1, error_ms=2)
    assert clock_quality.latency(ntp, other) == {
        "ms": 7,
        "method": "Estimated latency · NTP",
        "error_ms": 3,
    }
    assert clock_quality.latency(ntp, dict(other, error_ms=51))["ms"] is None
    sim = clock_quality.Simulation()
    for t, age in [(5, None), (6, 1), (6, None), (2, None)]:
        sim.update(t * 1e6, 1)
        assert sim.age(5e6, 1.1, 2) == age
    db = Path(os.environ["AU"]) / "tests/vision.sqlite"
    with (
        closing(sqlite3.connect(db.as_uri() + "?mode=ro&immutable=1", uri=True)) as src,
        closing(sqlite3.connect(":memory:")) as con,
    ):
        src.backup(con)
        con.row_factory = sqlite3.Row
        args = dict(
            con.execute("select session,device,instance from devices").fetchone(), axis="event"
        )
        # Batch everything at a single arrival. Then invert arrival order.
        for arrival in ("42", "10000-rowid"):
            con.execute(
                "update spans set received_ms="
                + arrival
                + ",payload=json_set(payload,'$.received_ms',"
                + arrival
                + ")"
            )
            d = profiler.profile(con, args)
            assert len(d["points"]) == len({p["t"] for p in d["points"]}) == 50
            assert [p["t"] for p in d["points"]] == sorted(p["t"] for p in d["points"])
        assert not profiler.profile(con, dict(args, instance="after-restart"))["groups"]
        con.execute(
            "update spans set payload=json_remove(payload,'$.clock_domain') where rowid=(select min(rowid) from spans)"
        )
        assert profiler.profile(con, args)["axis"] == "unavailable"
        assert profiler.profile(con, dict(args, axis="received"))["axis"] == "received"
    print(
        "A04 PASS batch, out-of-order receipt, reboot, wall step, NTP uncertainty, paused/rewound simulation and missing clock"
    )


def quality():
    base = {
        "quality": "valid",
        "quality_version": 1,
        "cores_pct": {"Core0": 100, "Core1": 100},
        "total_cores": 2,
        "valid_cores": 2,
        "load_source": "rknpu/debugfs",
        "load_pct": 100,
        "max_core_pct": 100,
        "ttl_ms": 500,
        "age_ms": 10,
    }
    for edit, status in [
        ({}, "valid"),
        ({"cores_pct": {"Core0": 100}}, "invalid"),
        ({"load_pct": 50}, "invalid"),
        ({"age_ms": 501}, "stale"),
        ({"quality": "permission_denied"}, "permission_denied"),
    ]:
        n = dict(base, **edit)
        qualify({"hardware": {"npu": n}})
        assert n["quality"] == status
        assert n["load_pct"] == (100 if status == "valid" else None)
    print("A01 PASS verified 100 and rejected partial, bad aggregate, stale and denied")


if __name__ == "__main__":
    net()
    clock()
    quality()
