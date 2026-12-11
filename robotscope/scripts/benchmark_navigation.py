"""Measure the deterministic fortress_room replay on this host with and without a local Agent."""

import argparse
import csv
import hashlib
import json
import os
import platform
import socket
import sqlite3
import subprocess
import time
import urllib.request
from contextlib import closing, contextmanager
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
PACKAGE = ROOT / "ros2_ws/src/autonomous_exploration"


def free_port():
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


@contextmanager
def monitor(folder, name):
    config = json.loads((ROOT / "robotscope/config/agent.json").read_text())
    config.update(names=[name], discover_every=1)
    cfg = folder / "agent.json"
    cfg.write_text(json.dumps(config))
    web, tcp = free_port(), free_port()
    while web == tcp:
        tcp = free_port()
    db = folder / "telemetry.sqlite"
    with (folder / "monitor.log").open("w") as log:
        child = subprocess.Popen(
            [
                ROOT / "robotscope/scripts/run",
                "local",
                "--config",
                cfg,
                "--device",
                "offline-room-replay",
                "--port",
                str(web),
                "--telemetry-port",
                str(tcp),
                "--db",
                db,
            ],
            stdout=log,
            stderr=subprocess.STDOUT,
        )
        try:
            client = urllib.request.build_opener(urllib.request.ProxyHandler({}))
            until = time.monotonic() + 12
            while time.monotonic() < until:
                if child.poll() is not None:
                    raise RuntimeError("monitor exited before sampling")
                try:
                    with client.open(
                        f"http://127.0.0.1:{web}/api/records?kind=sample&limit=1", timeout=1
                    ) as response:
                        if json.load(response):
                            break
                except OSError:
                    pass
                time.sleep(0.1)
            else:
                raise RuntimeError("no Agent sample before replay")
            yield db
        finally:
            child.terminate()
            child.wait(10)


def replay(binary, folder):
    output = folder / "snapshot"
    args = [
        binary,
        PACKAGE / "test/fixtures/fortress_room",
        PACKAGE / "config/exploration.yaml",
        "-3.5",
        "0",
        "0",
        output,
    ]
    with (folder / "replay.log").open("w") as log:
        start = time.monotonic()
        child = subprocess.Popen(args, stdout=log, stderr=subprocess.STDOUT)
        _, status, usage = os.wait4(child.pid, 0)
        elapsed = time.monotonic() - start
        child.returncode = os.waitstatus_to_exitcode(status)
        if child.returncode:
            raise subprocess.CalledProcessError(child.returncode, args)
    with (output / "metrics.csv").open() as file:
        metrics = next(csv.DictReader(file))
    return dict(
        wall_s=round(elapsed, 4),
        cpu_s=round(usage.ru_utime + usage.ru_stime, 4),
        peak_rss_kib=usage.ru_maxrss,
        state=metrics["state"],
        distance_m=float(metrics["distance_m"]),
        elapsed_sim_s=float(metrics["elapsed_sim_s"]),
        plans=int(metrics["plans"]),
        planning_failures=int(metrics["planning_failures"]),
    ), child.pid


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--replay", required=True, type=Path)
    p.add_argument("--out", required=True, type=Path)
    args = p.parse_args()
    binary = args.replay.resolve()
    if not binary.is_file() or binary.name != "room_replay":
        p.error("provide the built offline room_replay executable")
    args.out = args.out.resolve()
    args.out.mkdir(parents=True)
    results = []
    for i, mode in enumerate(("off", "on", "on", "off")):
        folder = args.out / f"{i + 1}-{mode}"
        folder.mkdir()
        if mode == "on":
            with monitor(folder, binary.name) as db:
                sample, pid = replay(binary, folder)
            with closing(sqlite3.connect(db.as_uri() + "?mode=ro", uri=True)) as con:
                sample["observed_samples"] = con.execute(
                    """SELECT count(*) FROM records r WHERE r.kind='sample'
                      AND EXISTS(SELECT 1 FROM json_each(r.payload,'$.data.processes') WHERE json_extract(value,'$.pid')=?)""",
                    (pid,),
                ).fetchone()[0]
            if not sample["observed_samples"]:
                raise RuntimeError("Agent did not observe this replay instance")
        else:
            sample, _ = replay(binary, folder)
        results.append(dict(mode=mode, **sample))
    doc = dict(
        scene="fortress_room west; initial x/y/yaw = -3.5/0/0",
        device=platform.machine(),
        kernel=platform.release(),
        replay_sha256=hashlib.sha256(binary.read_bytes()).hexdigest(),
        agent_interval_ms=1000,
        runs=results,
        scope="Offline deterministic navigation replay. On/off controls one additional Agent+Server; existing field telemetry continues.",
    )
    (args.out / "summary.json").write_text(json.dumps(doc, ensure_ascii=False, indent=2) + "\n")
    print(json.dumps(results, ensure_ascii=False))


if __name__ == "__main__":
    main()
