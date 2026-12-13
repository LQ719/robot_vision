import os, time, subprocess, urllib.request, json, tempfile
from pathlib import Path

root = Path(__file__).resolve().parents[1]
from test_integration import free_port

tcp = free_port()
http = free_port()
with tempfile.TemporaryDirectory() as folder:
    p = subprocess.Popen(
        [
            root / "scripts/run",
            "local",
            "--device",
            "local",
            "--db",
            folder + "/db",
            "--port",
            str(http),
            "--telemetry-port",
            str(tcp),
        ],
        env=dict(os.environ, ROBOTSCOPE_SCHED_SECONDS="3"),
    )
    try:
        time.sleep(7)
        with urllib.request.urlopen(f"http://127.0.0.1:{http}/api/records?kind=sample") as resp:
            data = [r["data"] for r in json.load(resp)][::-1]
        rows = [r["processes"][0] for r in data]
        print([(r["sched_deep"], r["scheduler"], r["context"].get("affinity")) for r in rows])
        assert rows[0]["sched_deep"] and not rows[-1]["sched_deep"]
        if "se.nr_migrations" in Path("/proc/self/sched").read_text():
            assert "migrations" in rows[0]["scheduler"]
        assert "migrations" not in rows[-1]["scheduler"]
        if Path("/proc/self/schedstat").is_file():
            assert rows[-1]["tasks"][0]["scheduler"]["runtime_ns"] > 0
        assert all(x["sched_wait_enabled"] or "wait_ns" not in x["scheduler"] for x in rows)
        print(
            "pressure",
            data[-1]["system"]["pressure"],
            "mean cpu_pct",
            sum(x["cpu_pct"] for x in rows[1:]) / (len(rows) - 1),
            "collect_ms",
            sum(r["agent"]["collect_ms"] for r in data) / len(data),
        )
    finally:
        p.terminate()
        assert p.wait(10) == 0
