#!/usr/bin/env python3
"""RobotScope distributed data recording and offline tools."""

import argparse
import json
import sqlite3
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from capture.session import DEFAULT, MODES, catalog
from capture.archive import KINDS, attach, clock_status, compress, episode


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("record")
    p.add_argument("--ready-fd", type=int, help=argparse.SUPPRESS)
    p.add_argument("--config", type=Path, default=DEFAULT)
    p.add_argument("--root", type=Path, default=ROOT / "data/sessions")
    p.add_argument("--robot", default="robot01")
    p.add_argument("--session")
    p.add_argument("--environment", choices=("simulation", "real_robot"), default="simulation")
    p.add_argument("--mode", choices=MODES, default="navigation")
    p.add_argument(
        "--control-topics",
        action="store_true",
        help="record mapped raw command channels on compatible installations",
    )
    p.add_argument("--duration", type=float)
    p.add_argument("--storage", choices=("sqlite3", "mcap"), default="sqlite3")
    for k in ("free-mib", "quota-mib", "segment-mib", "segment-seconds"):
        p.add_argument("--" + k, type=int)
    for k in ("scene", "batch", "expert"):
        p.add_argument("--" + k)
    p.add_argument("--labels", choices=("field", "isolated_fixture"), default="field")
    p.add_argument(
        "--replay-source", type=Path, help="verified input session used for open-loop evaluation"
    )
    p.add_argument("--telemetry-db", type=Path)
    p.add_argument("--telemetry-session")
    p = sub.add_parser("verify")
    p.add_argument("folder", type=Path)
    p = sub.add_parser("list")
    p.add_argument("--root", type=Path, default=ROOT / "data/sessions")
    p = sub.add_parser("attach")
    p.add_argument("folder", type=Path)
    p.add_argument("kind", choices=KINDS)
    p.add_argument("source", type=Path)
    p.add_argument("--copy", action="store_true")
    p = sub.add_parser("episode")
    p.add_argument("folder", type=Path)
    p.add_argument("id")
    p.add_argument("--start-ns", type=int, required=True)
    p.add_argument("--end-ns", type=int, required=True)
    p.add_argument(
        "--outcome", choices=("success", "failure", "aborted", "unknown"), default="unknown"
    )
    p.add_argument("--reason")
    p.add_argument("--epoch", type=int)
    p = sub.add_parser("compress")
    p.add_argument("folder", type=Path)
    p = sub.add_parser("dataset")
    p.add_argument("folders", type=Path, nargs="+")
    p.add_argument("--out", type=Path, required=True)
    p.add_argument("--alignment", choices=("controller", "approximate"), default="controller")
    p = sub.add_parser("spool")
    p.add_argument("--root", type=Path, default=ROOT / "data/spool")
    p.add_argument("--robot", required=True)
    p.add_argument("--session", required=True)
    p.add_argument("--config", type=Path, default=DEFAULT)
    p.add_argument("--environment", choices=("simulation", "real_robot"), default="simulation")
    p.add_argument("--mib", type=int, default=32)
    p.add_argument("--segments", type=int, default=256)
    p.add_argument("--hours", type=float, default=24)
    p.add_argument("--destination", type=Path, help="PC session root, local or via SSH")
    p.add_argument("--peer", help="SSH host")
    p.add_argument("--remote-tool", default="robotscope/scripts/run")
    p.add_argument("--kib-s", type=float, default=64)
    p = sub.add_parser("ingest")
    p.add_argument("--root", type=Path, required=True)
    p.add_argument("--sha", required=True)
    p = sub.add_parser("faults")
    p.add_argument("folder", type=Path)
    p.add_argument("--at-ns", type=int)
    p.add_argument("--id", default="operator")
    p.add_argument("--pre", type=float, default=60)
    p.add_argument("--post", type=float, default=30)
    for name in ("replay", "_play"):
        p = sub.add_parser(name)
        p.add_argument("folder", type=Path)
        if name == "replay":
            p.add_argument("--domain", type=int, required=True)
        p.add_argument("--kind", choices=("navigation", "vision"), default="navigation")
        p.add_argument("--role", action="append")
        p.add_argument("--rate", type=float, default=1)
        p.add_argument("--offset", type=float, default=0)
        p.add_argument("--fault")
        p.add_argument("--paused", action="store_true")
    p = sub.add_parser("replay-control")
    p.add_argument("folder", type=Path)
    p.add_argument("--domain", type=int, required=True)
    p.add_argument("action", choices=("pause", "resume", "rate"))
    p.add_argument("--rate", type=float, default=1)
    p = sub.add_parser("compare")
    p.add_argument("a", type=Path)
    p.add_argument("b", type=Path)
    p = sub.add_parser("clock-check")
    p.add_argument("--peer")
    p.add_argument("--folder", type=Path)
    args = parser.parse_args()
    if args.cmd == "record":
        from capture.record import record

        result = record(args)
    elif args.cmd == "verify":
        from capture.bags import verify

        result = verify(args.folder)
    elif args.cmd == "attach":
        result = attach(args.folder, args.kind, args.source, args.copy)
    elif args.cmd == "episode":
        result = episode(
            args.folder, args.id, args.start_ns, args.end_ns, args.outcome, args.reason, args.epoch
        )
    elif args.cmd == "dataset":
        from capture.dataset import export

        result = export(args.folders, args.out, args.alignment)
        result["ok"] = result["usable"]
    elif args.cmd == "spool":
        from capture.spool import run

        result = run(args)
    elif args.cmd == "ingest":
        from capture.spool import MAX_SEGMENT, ingest

        result = ingest(args.root, sys.stdin.buffer.read(MAX_SEGMENT + 1), args.sha)
    elif args.cmd == "faults":
        from capture.faults import window, detect

        result = (
            detect(args.folder, args.pre, args.post)
            if args.at_ns is None
            else window(args.folder, args.id, args.at_ns, args.pre, args.post)
        )
    elif args.cmd in ("replay", "_play", "compare", "replay-control"):
        from capture import replay

        if args.cmd == "replay":
            result = replay.start(args)
        elif args.cmd == "_play":
            result = replay.play(args)
        elif args.cmd == "compare":
            result = replay.compare(args.a, args.b)
        else:
            result = replay.control(args)
    elif args.cmd == "compress":
        result = compress(args.folder)
    elif args.cmd == "clock-check":
        result = clock_status(args.peer)
        if args.folder:
            from capture.session import atomic, read

            read(args.folder / "manifest.json")
            atomic(args.folder / "configuration/clock_check.json", result)
            if args.peer:
                import hashlib

                key = hashlib.sha256(args.peer.encode()).hexdigest()
                atomic(args.folder / "configuration/clock_peers" / (key + ".json"), result)
    else:
        result = catalog(args.root)
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return int(isinstance(result, dict) and result.get("ok") is False)


if __name__ == "__main__":
    try:
        sys.exit(main())
    except (
        OSError,
        ValueError,
        RuntimeError,
        ImportError,
        KeyError,
        sqlite3.Error,
        subprocess.TimeoutExpired,
    ) as exc:
        sys.exit(str(exc))
