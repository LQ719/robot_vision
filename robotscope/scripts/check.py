"""只读检查网卡或验证 RSCP 回显，不改变网络设置。"""

import argparse
import ipaddress
import json
from pathlib import Path
import shutil
import socket
import struct
import subprocess
import sys
import time
import uuid


def nic(name):
    if name not in {label for _, label in socket.if_nameindex()} or name.startswith("-"):
        raise ValueError("接口不存在")
    for args in [
        ["ip", "-br", "link"],
        *[["ethtool", opt, name] for opt in ("-i", "-k", "-g", "-S")],
    ]:
        print("$", *args, flush=True)
        if not shutil.which(args[0]):
            print("工具未安装", args[0])
        elif subprocess.call(args):
            print("驱动未提供或权限不足")
    device = Path("/sys/class/net") / name / "device"
    try:
        print("platform driver", (device / "driver").resolve(strict=True).name)
        print(
            "device tree",
            (device / "of_node/compatible").read_bytes().replace(b"\0", b" ").decode(),
        )
    except OSError:
        print("无设备树或平台驱动信息")
    for field in ("cpu_capacity", "cpufreq/cpuinfo_max_freq"):
        values = {}
        for cpu in sorted(Path("/sys/devices/system/cpu").glob("cpu[0-9]*")):
            try:
                values[cpu.name] = int((cpu / field).read_text())
            except (OSError, ValueError):
                continue
        print(field, values or "不可用")
    for path in (
        "/proc/pressure/cpu",
        "/proc/pressure/io",
        "/proc/self/io",
        "/sys/fs/cgroup/cgroup.controllers",
    ):
        print(path, "可用" if Path(path).exists() else "不可用")


def check(host, port):
    header = struct.Struct("!4sHHIQ")

    def frame(kind, seq=0, body=b""):
        return header.pack(b"RSCP", 1, kind, len(body), seq) + body

    body = json.dumps(
        dict(device="check", instance=uuid.uuid4().hex, channel="trace", metadata={})
    ).encode()
    with socket.create_connection((str(host), port), timeout=3) as sock:
        start = time.monotonic()
        sock.sendall(frame(1, body=body) + frame(3, 1))
        with sock.makefile("rb") as stream:
            echo = stream.read(header.size)
        if echo != frame(4, 1):
            raise ValueError("未收到 RSCP v1 Pong，请检查端口、SSH 转发或 IP 白名单")
        sock.sendall(frame(5))
        print(f"RSCP v1 Pong {host}:{port} {(time.monotonic() - start) * 1000:.1f} ms")


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--nic", help="仅运行本地网卡与 CPU 拓扑检查，例如 eth0")
    p.add_argument("--host", type=ipaddress.IPv4Address, default="127.0.0.1")
    p.add_argument("--port", type=int, default=9411)
    a = p.parse_args()
    if not 1 <= a.port <= 65535:
        p.error("port 1..65535")
    try:
        nic(a.nic) if a.nic else check(a.host, a.port)
    except (OSError, ValueError) as exc:
        sys.exit(str(exc))
