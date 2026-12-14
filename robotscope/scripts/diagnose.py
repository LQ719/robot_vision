#!/usr/bin/env python3
"""Explicit local captures. No shell interpolation, web endpoint or privilege escalation."""

import argparse
import ipaddress
import json
import os
import resource
import sqlite3
import subprocess
import sys
import time
import uuid
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def command(a, out):
    pid = str(a.pid)
    seconds = str(a.seconds)
    if a.tool == "archive":
        if not a.file or not a.file.is_file() or a.file.stat().st_size > 32 << 20:
            raise ValueError("--file must identify an existing capture of at most 32 MiB")
        return ["cp", "--", a.file.resolve(), out / ("capture-" + a.file.name)]
    if a.tool in ("gdb", "perf-stat", "perf-record", "strace", "pidstat") and (
        a.pid is None or a.pid <= 1
    ):
        raise ValueError("choose the monitored test PID with --pid")
    if a.tool in ("strace", "perf-record") and not a.safe_stopped:
        raise ValueError("--safe-stopped required for intrusive sampling on a test process")
    if a.tool == "gdb":
        if not a.safe_stopped:
            raise ValueError(
                "--safe-stopped confirms a simulation, test process or safely stopped robot"
            )
        return ["gdb", "-nx", "-batch", "-p", pid, "-ex", "thread apply all bt", "-ex", "detach"]
    if a.tool == "core":
        if not a.executable or not a.core:
            raise ValueError("supply --executable and --core from the same build")
        return [
            "gdb",
            "-nx",
            "-batch",
            a.executable.resolve(),
            a.core.resolve(),
            "-ex",
            "thread apply all bt",
        ]
    if a.tool == "strace":
        return ["timeout", "-s", "INT", seconds, "strace", "-f", "-c", "-p", pid]
    if a.tool == "perf-stat":
        return [
            "perf",
            "stat",
            "-e",
            "task-clock,context-switches,page-faults",
            "-p",
            pid,
            "--",
            "sleep",
            seconds,
        ]
    if a.tool == "perf-record":
        return [
            "perf",
            "record",
            "-F",
            "49",
            "-g",
            "-p",
            pid,
            "-o",
            out / "perf.data",
            "--",
            "sleep",
            seconds,
        ]
    if a.tool == "pidstat":
        return ["pidstat", "-rudw", "-p", pid, "1", seconds]
    if a.tool == "tcpdump":
        if not a.interface or not (Path("/sys/class/net") / Path(a.interface).name).is_dir():
            raise ValueError("select an existing --interface")
        return [
            "timeout",
            "-s",
            "INT",
            seconds,
            "tcpdump",
            "-p",
            "-i",
            a.interface,
            "-s",
            "128",
            "-c",
            "4096",
            "-w",
            out / "capture.pcap",
            "udp or tcp port 9411",
        ]
    if a.tool == "iperf3":
        return ["iperf3", "-c", str(ipaddress.ip_address(a.peer)), "-t", seconds, "-J"]
    return ["dmesg", "--level=err,warn"]


def file_limit():
    n = 32 << 20
    resource.setrlimit(resource.RLIMIT_FSIZE, (n, n))


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument(
        "tool",
        choices=[
            "gdb",
            "core",
            "strace",
            "perf-stat",
            "perf-record",
            "pidstat",
            "tcpdump",
            "iperf3",
            "dmesg",
            "archive",
        ],
    )
    p.add_argument("--db", type=Path, default=ROOT / "data/history.sqlite")
    p.add_argument("--session", required=True)
    p.add_argument("--device", required=True)
    p.add_argument("--incident")
    p.add_argument("--pid", type=int)
    p.add_argument("--interface")
    p.add_argument("--peer")
    p.add_argument("--file", type=Path, help="existing capture or packaged ROS trace to index")
    p.add_argument("--core", type=Path)
    p.add_argument("--executable", type=Path)
    p.add_argument("--safe-stopped", action="store_true")
    p.add_argument("--seconds", type=int, default=5)
    args = p.parse_args()
    if not 1 <= args.seconds <= 60:
        p.error("seconds must be in 1..60")
    os.umask(0o077)
    with sqlite3.connect(args.db.resolve().as_uri() + "?mode=rw", uri=True, timeout=2) as db:
        db.execute("PRAGMA foreign_keys=ON")
        if not db.execute(
            "SELECT 1 FROM devices WHERE session=? AND device=?", (args.session, args.device)
        ).fetchone():
            p.error("unknown session/device")
        if (
            args.incident
            and not db.execute(
                "SELECT 1 FROM incidents WHERE session=? AND device=? AND incident_id=?",
                (args.session, args.device, args.incident),
            ).fetchone()
        ):
            p.error("unknown incident for session/device")
        archive = args.db.resolve().parent / "diagnostics"
        if archive.exists() and (
            sum(f.stat().st_size for f in archive.rglob("*") if f.is_file()) > 192 << 20
            or sum(1 for _ in archive.iterdir()) >= 128
        ):
            p.error("diagnostic archive full; move reviewed captures before recording")
        out = archive / uuid.uuid4().hex
        try:
            cmd = command(args, out)
        except (ValueError, TypeError) as e:
            p.error(str(e))
        out.mkdir(parents=True)
        started = time.time_ns() // 1_000_000
        with (out / "output.txt").open("w") as log:
            try:
                result = subprocess.run(
                    cmd,
                    stdout=log,
                    stderr=subprocess.STDOUT,
                    timeout=args.seconds + 10,
                    preexec_fn=file_limit,
                )
                code = result.returncode
                if args.tool == "perf-record" and code == 0:
                    code = subprocess.run(
                        ["perf", "report", "--stdio", "-i", out / "perf.data"],
                        stdout=log,
                        stderr=subprocess.STDOUT,
                        timeout=30,
                        preexec_fn=file_limit,
                    ).returncode
            except (OSError, subprocess.TimeoutExpired) as e:
                print(e, file=log)
                code = 1
        manifest = dict(
            session=args.session,
            device=args.device,
            incident_id=args.incident,
            tool=args.tool,
            pid=args.pid,
            kernel=os.uname().release,
            wall_ms=started,
            exit_code=code,
        )
        (out / "manifest.json").write_text(json.dumps(manifest, indent=2))
        db.execute(
            "INSERT INTO artifacts VALUES(?,?,?,?,?,?)",
            (args.session, args.device, started, args.tool, str(out), args.incident),
        )
    print(out)
    # timeout(1) returns 124 when a bounded attach/capture reaches its requested duration.
    return 0 if code == 124 and args.tool in ("strace", "tcpdump") else int(code != 0)


if __name__ == "__main__":
    sys.exit(main())
