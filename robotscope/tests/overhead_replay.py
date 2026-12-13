"""Replay a closed capture into a disposable DB, with identical backpressure for both writers."""

import argparse
from collections import Counter
from contextlib import closing
import hashlib
import json
from pathlib import Path
import sqlite3
import sys
import tempfile
import time


def packets(path, offset, seconds):
    # Never open a running database in immutable mode.
    wal = Path(str(path) + "-wal")
    if wal.exists() and wal.stat().st_size:
        raise RuntimeError("use a checkpointed, stopped capture")
    with closing(sqlite3.connect(path.as_uri() + "?immutable=1&mode=ro", uri=True)) as db:
        session, start, state = db.execute(
            "SELECT id,started_ms,state FROM sessions ORDER BY started_ms DESC LIMIT 1"
        ).fetchone()
        if state != "stopped":
            raise RuntimeError("capture is not stopped")
        begin = start + offset * 1000
        rows = db.execute(
            """SELECT payload FROM spans INDEXED BY trace_by_time
            WHERE session=? AND received_ms>=? AND received_ms<? ORDER BY received_ms""",
            (session, begin, begin + seconds * 1000),
        )
        last = packet = None
        batch = []
        for (payload,) in rows:
            row = json.loads(payload)
            stamp = row.pop("received_ms")
            dev, inst, proc = (
                row.pop(k) for k in ("device_id", "agent_instance", "process_instance_id")
            )
            key = stamp, dev, inst, proc
            if key != last or len(batch) >= 64:
                if last:
                    yield packet
                batch = []
                packet = dict(
                    device=dev,
                    instance=inst,
                    kind="trace",
                    received_ms=stamp,
                    receiver_mono_ms=stamp - start,
                    wire_bytes=0,
                    data=dict(schema_version=1, process_instance_id=proc, spans=batch),
                )
                last = key
            for field in ("schema_version", "session_id"):
                row.pop(field, None)
            packet["wire_bytes"] += len(payload)
            batch.append(row)
        if last:
            yield packet


def written():
    if not Path("/proc/self/io").exists():
        return None
    return int(Path("/proc/self/io").read_text().split("\nwrite_bytes: ")[1].split()[0])


def run(args):
    sys.path.insert(0, str(args.server.resolve()))
    from history import Writer, read_db
    from hub import Hub
    from profiler import identity, metric

    data = list(packets(args.source.resolve(), args.offset, args.seconds))
    expected = {}
    pipelines = Counter()
    digest = hashlib.sha256()
    for r in data:
        digest.update(json.dumps(r, sort_keys=True).encode())
        for span in r["data"]["spans"]:
            pipelines[span["pipeline"]] += 1
            s = dict(span, process_instance_id=r["data"]["process_instance_id"])
            key = (
                r["device"],
                r["instance"],
                r["received_ms"] // 60000,
                json.dumps(identity(s), separators=(",", ":")),
                metric(s),
            )
            n, total, peak = expected.get(key, (0, 0, 0))
            dt = span["duration_ns"]
            expected[key] = n + 1, total + dt, max(peak, dt)
    assert data and pipelines["ros"]
    with tempfile.TemporaryDirectory(dir=args.work) as tmp:
        path = Path(tmp) / "benchmark.sqlite"
        w = Writer(
            path,
            "overhead",
            1,
            max_mib=2048,
            profile=dict(detail_every=1, max_spans=500000, ros_detail_ms=args.interval),
        )
        hub = Hub(w, 60, 30)
        start_io, start_cpu, start = written(), time.process_time(), time.monotonic()
        w.start()
        try:
            for r in data:
                while w.tracebox.stats()[0] >= 32:
                    if w.error or time.monotonic() - start > 240:
                        raise RuntimeError(w.status())
                    time.sleep(0.005)
                hub.ingest(r)
            while w.tracebox.stats()[0] and not w.error and time.monotonic() - start < 240:
                time.sleep(0.005)
        finally:
            hub.expire(True)
            w.stopping.set()
            w.join(16)
        cpu, wall, io = (
            time.process_time() - start_cpu,
            time.monotonic() - start,
            (written() - start_io if start_io is not None else None),
        )
        assert not w.is_alive() and not w.error and not w.lost and w.tracebox.stats() == (0, 0), (
            w.status()
        )
        with closing(read_db(path)) as db:
            assert db.execute("pragma quick_check").fetchone()[0] == "ok"
            actual = {
                tuple(a[:5]): tuple(a[5:])
                for a in db.execute(
                    "SELECT device,instance,minute,workload,metric,n,total_ns,peak_ns FROM trace_minutes"
                )
            }
            assert actual == expected
            saved = dict(db.execute("SELECT pipeline,count(*) FROM spans GROUP BY pipeline"))
            assert all(saved.get(k) == n for k, n in pipelines.items() if k != "ros")
            if not args.interval:
                assert saved == pipelines
            print(
                json.dumps(
                    dict(
                        input_sha256=digest.hexdigest(),
                        input=pipelines,
                        batches=len(data),
                        saved=saved,
                        minutes_checked=len(actual),
                        dropped=w.tracebox.stats()[1],
                        db_bytes=path.stat().st_size,
                        write_bytes=io,
                        cpu_s=round(cpu, 3),
                        elapsed_s=round(wall, 3),
                        commits=w.commits,
                        events=db.execute("select count(*) from events").fetchone()[0],
                        check="ok",
                    )
                )
            )


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("source", type=Path)
    p.add_argument("--server", type=Path, default=Path(__file__).resolve().parents[1] / "server")
    p.add_argument("--work", type=Path, default=Path.cwd())
    p.add_argument("--offset", type=int, default=120)
    p.add_argument("--seconds", type=int, default=60)
    p.add_argument("--interval", type=int, default=1000)
    run(p.parse_args())
