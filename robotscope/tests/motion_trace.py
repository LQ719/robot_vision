"""Run only the repository's isolated ROS safety fixture, record and check the real callbacks."""

import argparse
import json
import os
from pathlib import Path
import sqlite3
import subprocess
import sys
import time
import urllib.request
import uuid
from contextlib import closing
from test_integration import free_port, ROOT

sys.path.insert(0, str(ROOT / "server"))
from motion import overlap
from metrics import summarize


def validate(path):
    with closing(sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True)) as con:
        rows = [
            json.loads(row[0]) for row in con.execute("SELECT payload FROM spans ORDER BY start_ns")
        ]
    cases = {}
    for s in rows:
        cases.setdefault(s["process_instance_id"], []).append(s)
    actual = []
    work = []
    contention = 0
    sensors = 0
    concurrent = []
    for spans in cases.values():
        last = None
        busy = overlap(spans)
        for span in spans:
            if span["stage"] != "execution" or span["pipeline"] != "control":
                continue
            a = span["attributes"]
            assert "scheduling_delay_ms" not in a and "deadline_miss" not in a
            if last and "period_ms" in a:
                expected = (span["start_ns"] - last) / 1e6
                assert abs(a["period_ms"] - expected) < 1e-5
                assert abs(a["period_ms"] - a["target_period_ms"] - a["jitter_ms"]) < 1e-5
                actual.append(a["period_ms"])
            work.append(span["duration_ns"] / 1e6)
            if span["span_id"] in busy:
                concurrent.append(span["span_id"])
            contention += bool(a.get("lock_busy"))
            sensors += bool(a.get("sensor_stale"))
            last = span["start_ns"]
    assert len(actual) > 25 and any(s["stage"] == "map_update" for s in rows)
    print(
        json.dumps(
            dict(
                source="isolated ROS safety fixture",
                instances=len(cases),
                span_count=len(rows),
                cycle_count=len(work),
                lock_busy=contention,
                stale_cycles=sensors,
                overlap_count=len(concurrent),
                period_ms=summarize(actual),
                execution_ms=summarize(work),
                stages=sorted(set(s["stage"] for s in rows)),
            ),
            ensure_ascii=False,
        )
    )


def exercise(args):
    web = free_port()
    tcp = free_port()
    while tcp == web:
        tcp = free_port()
    env = dict(os.environ, ROS_LOCALHOST_ONLY="1", ROBOTSCOPE_TRACE="rs-test-" + uuid.uuid4().hex)
    if args.db.exists():
        raise FileExistsError(args.db)
    p = subprocess.Popen(
        [
            ROOT / "scripts/run",
            "local",
            "--port",
            str(web),
            "--telemetry-port",
            str(tcp),
            "--db",
            args.db,
            "--device",
            "local-ros-fixture",
        ],
        env=env,
    )
    try:
        for _ in range(100):
            try:
                with urllib.request.urlopen(
                    f"http://127.0.0.1:{web}/api/records?kind=sample"
                ) as res:
                    if json.load(res):
                        break
            except OSError:
                pass
            time.sleep(0.1)
        else:
            raise TimeoutError("agent")
        subprocess.run(
            [
                "ctest",
                "--test-dir",
                args.ros_build,
                "--output-on-failure",
                "-R",
                "^test_ros_safety$",
                "--no-tests=error",
            ],
            env=env,
            check=True,
        )
        time.sleep(0.6)
    finally:
        p.terminate()
        assert p.wait(12) == 0
    validate(args.db)


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--ros-build", type=Path, required=True)
    ap.add_argument("--db", type=Path, required=True)
    exercise(ap.parse_args())
