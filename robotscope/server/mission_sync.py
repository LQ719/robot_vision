"""Receive completed exploration reports. Automatic follow is local, opt-in and live-only."""
import json
from pathlib import Path
import re
import shlex
import subprocess
import sys
import tempfile
import threading
import time

from archive_io import Files, MIB, checked_image

SNAPSHOT = re.compile(r"(?:completed|failure|manual)-[0-9]{19}-[0-9]+")
# Files used by the report, map and navigation views. Keep raw frames and photos on the board.
LIMITS = {
    "summary.yaml": 2, "map.yaml": 1, "map.pgm": 12, "topology.yaml": 2,
    "trajectory_modes.csv": 4, "trajectory.csv": 4, "trajectory_time.csv": 4,
    "metrics.csv": 4, "algorithm_parameters.yaml": 2, "first-lidar-scan.json": 4,
    "objects.json": 4, "trajectory-map.png": 12, "room-summary.png": 12,
}
ROOM = "room-summary.png"


def receive(root, stream):
    line = stream.readline(4096)
    while line == b"\n":
        line = stream.readline(4096)
    if not line:
        return None
    header = json.loads(line)
    if not isinstance(header, dict) or not isinstance(header.get("id"), str):
        raise ValueError("归档标识无效")
    mid, sizes = header["id"], header["sizes"]
    if (
        not SNAPSHOT.fullmatch(mid)
        or not isinstance(sizes, dict)
        or not {ROOM, "summary.yaml"} <= sizes.keys()
    ):
        raise ValueError("归档标识或文件清单无效")
    dest = root / mid
    root.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix=".receiving-", dir=root) as tmp:
        stage = Path(tmp)
        for name, size in sizes.items():
            if name not in LIMITS or type(size) is not int or not 0 <= size <= LIMITS[name] * MIB:
                raise ValueError("归档文件名或大小无效")
            data = stream.read(size)
            if len(data) != size:
                raise EOFError("传输中断，未发布本次归档")
            if name.endswith(".png"):
                checked_image(data, "PNG")
            (stage / name).write_bytes(data)
        Files(stage).yaml("summary.yaml")
        if dest.is_symlink():
            raise ValueError("拒绝写入符号链接目录")
        if not dest.exists():
            stage.rename(dest)
        else:
            # Never merge two different missions or replace the user's local evidence.
            existing = Files(dest)
            if existing.read("summary.yaml", 2 * MIB) != (stage / "summary.yaml").read_bytes():
                raise ValueError(f"同名任务内容不同，保留 PC 原归档 {mid}")
            if any((dest / name).is_symlink() for name in sizes):
                raise ValueError("归档包含符号链接")
            for name in sizes:
                path = dest / name
                if not path.exists() or (
                    name.endswith(".png")
                    and existing.read(name, LIMITS[name] * MIB) != (stage / name).read_bytes()
                ):
                    (stage / name).replace(path)
    return mid


def ssh_command(board, project, *, once=False, batch=False):
    if not isinstance(board, str) or not board or board.startswith("-") or any(c.isspace() for c in board):
        raise ValueError("无效的板端 SSH 目标")
    remote = ["python3", str(Path(project) / "robotscope/scripts/sync_missions.py"), "--send"]
    if once:
        remote.append("--once")
    cmd = [
        "ssh", "-T", "-o", "ServerAliveInterval=15", "-o", "ServerAliveCountMax=3",
        "-o", "ConnectTimeout=10",
    ]
    if batch:
        cmd.extend(["-o", "BatchMode=yes"])
    return [*cmd, "--", board, shlex.join(remote)]


class MissionSync:
    """One SSH stream for a configured archive root, independent of the telemetry receiver."""

    def __init__(self, root, config):
        self.root = Path(root).resolve()
        self.config = config
        self.checked = 0
        self.version = None
        self.worker = self.child = None
        self.state = "off"

    def poll(self):
        # Never block the HTTP loop on SSH or on a large report.
        now = time.monotonic()
        if now < self.checked:
            return self.state
        self.checked = now + 2
        try:
            try:
                version = self.config.stat().st_mtime_ns
            except FileNotFoundError:
                version = None
            if version == self.version:
                return self.state
            self.close()
            self.version = version
            if version is not None:
                settings = json.loads(self.config.read_text())
                if settings["mission_root"] == str(self.root):
                    cmd = ssh_command(settings["board"], settings["board_project"], batch=True)
                    self.stopping = threading.Event()
                    self.state = "connecting"
                    self.worker = threading.Thread(
                        target=self._follow, args=(cmd, self.stopping), daemon=True, name="mission-sync"
                    )
                    self.worker.start()
        except (KeyError, TypeError, ValueError, OSError) as exc:
            self.state = "config-error"
            print(f"归档同步配置无效，{exc}", file=sys.stderr)
        return self.state

    def _follow(self, command, stopping):
        delay = 5
        while not stopping.is_set():
            try:
                self.state = "connecting"
                with subprocess.Popen(
                    command, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, start_new_session=True
                ) as proc:
                    self.child = proc
                    try:
                        while not stopping.is_set():
                            mid = receive(self.root, proc.stdout)
                            if not mid:
                                raise EOFError("SSH 已断开")
                            delay = 5
                            self.state = "connected"
                            print(f"已同步 {mid}", flush=True)
                    finally:
                        if proc.poll() is None:
                            proc.terminate()
                        self.child = None
            except (OSError, EOFError, ValueError, TypeError, KeyError) as exc:
                if stopping.is_set():
                    break
                self.state = "retrying"
                print(f"归档同步中断，{delay} 秒后重试。{exc}", file=sys.stderr, flush=True)
                stopping.wait(delay)
                delay = min(delay * 2, 60)

    def close(self):
        if self.worker:
            self.stopping.set()
            child = self.child
            if child and child.poll() is None:
                child.terminate()
            self.worker.join(timeout=3)
            if child and child.poll() is None:
                child.kill()
                self.worker.join(timeout=1)
            self.worker = None
        self.state = "off"
