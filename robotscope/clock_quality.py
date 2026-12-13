"""Use kernel boot identity for same-host correlation, NTP for bounded estimates only."""

import math
import re
import subprocess
import threading
import time
from pathlib import Path

try:
    BOOT = Path("/proc/sys/kernel/random/boot_id").read_text().strip()
except OSError:
    BOOT = None


def ntp():
    try:
        raw = subprocess.check_output(
            ["ntpq", "-n", "-c", "rv 0 offset,rootdelay,rootdisp,leap,stratum"],
            text=True,
            timeout=1,
            stderr=subprocess.DEVNULL,
        )
        fields = dict(re.findall(r"(\w+)=([^,\s]+)", raw))
        offset = float(fields["offset"])
        error = abs(float(fields["rootdelay"])) / 2 + float(fields["rootdisp"])
        if (
            fields["leap"] == "00"
            and 0 < int(fields["stratum"]) < 16
            and 0 <= error <= 50
            and abs(offset) <= 100
        ):
            return dict(synced=True, offset_ms=offset, error_ms=error, method="ntpq root distance")
    except (OSError, subprocess.SubprocessError, KeyError, ValueError):
        pass
    return dict(synced=False, method="Clock unsynchronized", offset_ms=None, error_ms=None)


class Quality:
    def __init__(self):
        self.last = {}
        self.stop = threading.Event()
        self.thread = None

    def start(self):
        if not self.thread:
            self.thread = threading.Thread(target=self.refresh, daemon=True, name="clock-quality")
            self.thread.start()

    def refresh(self):
        while not self.stop.is_set():
            self.last = {**ntp(), "mono": time.monotonic_ns(), "wall": time.time_ns()}
            self.stop.wait(15)

    def close(self):
        self.stop.set()
        if self.thread:
            self.thread.join(2)

    def snapshot(self):
        q = self.last
        m = time.monotonic_ns()
        w = time.time_ns()
        if (
            not q
            or m - q["mono"] > 30_000_000_000
            or abs((w - q["wall"]) - (m - q["mono"])) > 2_000_000
        ):
            return dict(synced=False, method="Clock unsynchronized", offset_ms=None, error_ms=None)
        return {k: q[k] for k in ("synced", "method", "offset_ms", "error_ms")}


def latency(src, dst):
    """Both events must be linked explicitly. No comparison of remote monotonic clocks."""
    if src.get("boot") and src["boot"] == dst.get("boot"):
        dt = (dst["mono"] - src["mono"]) / 1e6
        if dt >= 0:
            return {"ms": dt, "method": "local monotonic", "error_ms": None}
    elif all(q.get("synced") is True for q in (src, dst)):
        err = src["error_ms"] + dst["error_ms"]
        dt = (dst["wall"] - src["wall"]) / 1e6 + dst["offset_ms"] - src["offset_ms"]
        if math.isfinite(dt) and dt >= 0 and 0 <= err <= 50:
            return {"ms": dt, "method": "Estimated latency · NTP", "error_ms": err}
    return {"ms": None, "method": "Latency unavailable", "error_ms": None}


def stamp(quality):
    return dict(boot=BOOT, mono=time.monotonic_ns(), wall=time.time_ns(), **quality.snapshot())


class Simulation:
    def __init__(self):
        self.value = self.at = None
        self.state = "unavailable"

    def update(self, ns, at):
        if self.value is None or ns < self.value:
            self.state = "reset"
        elif self.value == ns:
            self.state = "paused"
        else:
            self.state = "running"
        self.value, self.at = ns, at

    def age(self, stamp, now, timeout):
        if self.state == "running" and now - self.at <= timeout and 0 < stamp <= self.value:
            return (self.value - stamp) / 1e6
        return None
