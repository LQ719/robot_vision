#!/usr/bin/env python3
"""Summarize repeated four-mode isolated controller/RKNN trials, retaining all individual observations."""

import argparse
from datetime import datetime, timezone
import json
from pathlib import Path
import platform
import statistics
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "robotscope"))
from capture.session import atomic, digest, read


def report(folders, out):
    runs = []
    for f in folders:
        m = read(f / "measurement.json")
        if not m.get("timer_ticks") or not m["vision_hz"]:
            raise ValueError("a timed NPU run is required")
        m["trial"] = f.name
        m["completed_utc"] = datetime.fromtimestamp(
            (f / "measurement.json").stat().st_mtime, timezone.utc
        ).isoformat()
        bag = f / "sessions/fixture/trial"
        if bag.exists():
            check = read(bag / "reports/integrity.json")
            status = read(bag / "recording.json")
            m["topics"] = {k: v["count"] for k, v in check["topics"].items()}
            m["bag_bytes"] = sum(i["bytes"] for i in check["files"])
            m["low_priority_events"] = [
                e["kind"]
                for e in status["events"]
                if e["kind"] in ("shed_low_priority", "restore_low_priority")
            ]
            if m["mode"] in ("navigation", "full"):
                ds = read(f / "dataset/dataset.json")
                m["dataset_evidence"] = ds["sessions"][0]["decode_errors"]
                m["episodes"] = list(ds["sessions"][0]["episodes"].values())
                m["spool"] = read(f / "outbox/fixture/trial/outbox.json")
            counts = list(status["streams"].values())
            received = sum(s["received"] for s in counts)
            m["local_drop_fraction"] = (
                sum(s["dropped"] + s.get("budget_dropped", 0) for s in counts) / received
                if received
                else None
            )
        runs.append(m)
    groups = {}
    for mode in ("off", "monitor", "navigation", "full"):
        g = [r for r in runs if r["mode"] == mode]
        if len(g) < 2:
            raise ValueError("at least two repetitions of every mode required")
        mean = lambda fn: round(statistics.mean(fn(r) for r in g), 4)
        groups[mode] = dict(
            repetitions=len(g),
            vision_hz=mean(lambda r: r["vision_hz"]),
            timer_period_p99_ms=mean(lambda r: r["timer_period_ms"][2]),
            timer_work_p99_ms=mean(lambda r: r["timer_work_ms"][2]),
            work_deadline_misses=sum(r["deadline_violations"] for r in g),
            total_timer_ticks=sum(r["timer_ticks"] for r in g),
            whole_period_misses=sum(r["missed_whole_periods"] for r in g),
            robot_collection_cpu_one_core_pct=mean(
                lambda r: sum(
                    v["cpu_one_core_pct"] for k, v in r["processes"].items() if k.startswith("board_")
                )
            ),
            pc_collection_cpu_one_core_pct=mean(
                lambda r: sum(
                    v["cpu_one_core_pct"] for k, v in r["processes"].items() if k.startswith("pc_")
                )
            ),
            valid_fraction=mean(lambda r: r["valid_fraction"])
            if mode in ("navigation", "full")
            else None,
        )
    base = groups["off"]
    nav = groups["navigation"]
    fps_loss = 100 * (1 - nav["vision_hz"] / base["vision_hz"])
    period_increase = 100 * (nav["timer_period_p99_ms"] / base["timer_period_p99_ms"] - 1)
    manifest = Path(read(folders[0] / "vision.json")["manifest"])
    model = manifest.parent / read(manifest)["rknn"]
    result = dict(
        schema=1,
        board=platform.machine(),
        kernel=platform.release(),
        ros="Humble",
        storage="sqlite3",
        baseline_commit=subprocess.check_output(
            ["git", "-C", ROOT, "rev-parse", "HEAD"], text=True
        ).strip(),
        measured_tree="working tree with collection changes",
        robot="RK3576",
        control_target_hz=20,
        input_camera_hz=15,
        input_size=[320, 240],
        image_sha256=digest(ROOT / "assets/meeting.jpg"),
        model_sha256=digest(model),
        params_sha256=digest(ROOT / "ros2_ws/src/autonomous_exploration/config/exploration.yaml"),
        label="isolated_fixture",
        placement="Board and PC processes on same RK3576 localhost. DDS may use shared memory. Camera fixed image; wheel pose fixed.",
        deadline_definition="work duration > 50 ms; report one whole skipped period separately (entry gap >= 100 ms). Callback-to-callback jitter is separate.",
        unknown=[
            "physical network bandwidth",
            "per-process kernel I/O counters absent",
            "Gazebo RTF",
            "physical navigation success/collision and independent guard interventions",
        ],
        checks=dict(
            monitor_cpu_at_most_3_pct=groups["monitor"]["robot_collection_cpu_one_core_pct"] <= 3,
            navigation_fps_loss_pct=round(fps_loss, 3),
            navigation_fps_within_5_pct=fps_loss <= 5,
            navigation_period_p99_increase_pct=round(period_increase, 3),
            navigation_period_p99_within_5_pct=period_increase <= 5,
        ),
        averages=groups,
        runs=runs,
    )
    if out.exists():
        raise FileExistsError(out)
    atomic(out, result)
    return result


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--out", type=Path, required=True)
    p.add_argument("folders", nargs="+", type=Path)
    opts = p.parse_args()
    r = report(opts.folders, opts.out)
    print(json.dumps(r["averages"], indent=2))
