"""Private boot key, public aggregate logs only. Never change power or clocks."""

import hashlib
import json
import os
import re
import subprocess
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
OUT = ROOT / "docs/v3.1"
WORK = Path(os.environ["AU"])


def capture():
    def read(p):
        return Path(p).read_text().strip()

    boot = hashlib.sha256(read("/proc/sys/kernel/random/boot_id").encode()).hexdigest()[:16]
    mem = {
        k: int(v)
        for k, v in re.findall(
            r"^(MemAvailable|MemTotal|SwapFree):\s+(\d+)", read("/proc/meminfo"), re.MULTILINE
        )
    }
    zones = {
        read(p / "type"): int(read(p / "temp")) / 1000
        for p in Path("/sys/class/thermal").glob("thermal_zone*")
    }
    inputs = {
        read(p.parent / "name") + "." + p.name: read(p)
        for p in Path("/sys/class/hwmon").glob("hwmon*/*_input")
        if p.name.startswith(("in", "curr", "power"))
    }
    return {
        "wall_ms": round(time.time() * 1000),
        "mono_ms": round(time.monotonic() * 1000),
        "boot": boot,
        "mem_kib": mem,
        "zones_c": zones,
        "hwmon_inputs": inputs,
    }


def safe(sample):
    return (
        max(sample["zones_c"].values()) < 78
        and sample["mem_kib"]["MemAvailable"] > 380000
        and sample["boot"] == (OUT / "boot.txt").read_text().strip()
    )


def log(label):
    s = capture()
    b = OUT / "boot.txt"
    if not b.exists():
        if label != "before":
            raise RuntimeError("请先执行开机周期检查")
        b.write_text(s["boot"] + "\n")
    result = subprocess.run(
        ["journalctl", "-k", "-b", "--no-pager", "-q", "-o", "cat"],
        check=False,
        capture_output=True,
        text=True,
    )
    if not result.stdout.strip():
        result = subprocess.run(
            [
                "sudo",
                "-n",
                "--",
                "/usr/bin/journalctl",
                "-k",
                "-b",
                "--no-pager",
                "-q",
                "-o",
                "cat",
            ],
            check=False,
            capture_output=True,
            text=True,
        )
    s["kernel_log_lines"] = len(result.stdout.splitlines())
    s["kernel_risk_matches"] = {
        pattern: len(re.findall(pattern, result.stdout, re.IGNORECASE))
        if s["kernel_log_lines"]
        else None
        for pattern in [
            "Out of memory:",
            "Killed process",
            "thermal shutdown",
            "critical temperature",
            "under-voltage",
            "kernel panic",
            "GPU fault",
            "RKNPU.*timeout",
        ]
    }
    s["safe"] = safe(s)
    with (OUT / "health.jsonl").open("a") as f:
        f.write(json.dumps(dict(stage=label, **s)) + "\n")
    print(
        label,
        s["boot"],
        s["mem_kib"]["MemAvailable"],
        max(s["zones_c"].values()),
        s["kernel_log_lines"],
        s["safe"],
    )
    if not s["safe"]:
        raise RuntimeError("停止压力验证，保留本轮记录")


if __name__ == "__main__":
    import sys

    log(sys.argv[1])
