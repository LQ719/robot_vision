"""Offline accelerated bounded retention and pressure test. No hardware or ROS calls."""

import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import time
import argparse

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "server"))
from history import Writer, read_db
from hub import Hub
from retention import minutes
from contextlib import closing


def run(seconds):
    with TemporaryDirectory() as folder:
        path = Path(folder) / "pressure.sqlite"
        w = Writer(
            path,
            "soak",
            1,
            max_mib=48,
            profile={
                "max_spans": 2048,
                "detail_every": 4,
                "burst_ms": 400,
                "rules": {"queue_wait_high": {"threshold": 5}},
            },
        )
        hub = Hub(w, 1, 1)
        sample = []
        w.start()
        start = time.monotonic()
        i = 0
        try:
            while time.monotonic() - start < seconds:
                now = int(time.monotonic() * 1000)

                def span(j):
                    ns = (i * 32 + j) * 10000000
                    dt = 8000000 if i == 10 else 1000000
                    return dict(
                        trace_id=str(i * 32 + j),
                        span_id="q",
                        stage="queue_wait",
                        pipeline="vision",
                        parent_span_id=None,
                        status="ok",
                        attributes=dict(model="soak"),
                        clock_domain="monotonic",
                        start_ns=ns,
                        end_ns=ns + dt,
                        duration_ns=dt,
                        thread_id=1,
                        sequence=i * 32 + j,
                    )

                payload = dict(
                    process_instance_id="load",
                    schema_version=1,
                    dropped=0,
                    depth=0,
                    capacity=32,
                    spans=[span(j) for j in range(32)],
                )
                record = dict(
                    device="fixture",
                    instance="i",
                    kind="trace",
                    received_ms=now,
                    receiver_mono_ms=now,
                    wire_bytes=len(json.dumps(payload)),
                    data=payload,
                )
                hub.ingest(record)
                if i % 20 == 0:
                    hub.ingest(record)
                i += 1
                if len(sample) * 10 <= time.monotonic() - start:
                    rss = int(Path("/proc/self/status").read_text().split("VmRSS:")[1].split()[0])
                    sample.append(
                        dict(
                            at=round(time.monotonic() - start, 2),
                            rss_kib=rss,
                            bytes=w.usage(),
                            queue=w.tracebox.stats()[0],
                        )
                    )
                time.sleep(0.02)
        finally:
            hub.expire(True)
            w.stopping.set()
            w.join(8)
        assert not w.is_alive() and not w.error and w.tracebox.stats() == (0, 0), w.status()
        assert not w.backlog() and not w.lost and not w.trace_stats()["trace_pre_buffered"]
        assert not w.trace_stats()["trace_recovery_lost"]
        with closing(read_db(path)) as con:
            raw = con.execute("select count(*) from spans").fetchone()[0]
            assert con.execute("pragma quick_check").fetchone()[0] == "ok"
            summary = minutes(con, dict(session="soak", device="fixture", instance="i"))
            assert sum(r["n"] for r in summary) == i * 32
            assert con.execute("select 1 from spans where trace='320'").fetchone()
            assert con.execute("select count(*) from events").fetchone()[0] == 2
            assert raw < 6144, raw
            print(
                json.dumps(
                    dict(
                        input=i * 32,
                        raw=raw,
                        seconds=round(time.monotonic() - start, 2),
                        memory=sample,
                        status=w.status(),
                        aggregates=summary,
                    )
                )
            )


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--seconds", default=60, type=int)
    run(parser.parse_args().seconds)
