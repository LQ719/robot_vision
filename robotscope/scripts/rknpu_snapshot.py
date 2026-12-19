"""Optional unprivileged sampler. Only the fixed cat command ever uses existing authorization."""

import argparse
import json
import os
import subprocess
import sys
import time
from pathlib import Path

SOURCE = Path("/sys/kernel/debug/rknpu/load")


def read_load(authorized_cat):
    if not authorized_cat:
        return SOURCE.read_text().strip()
    # 子进程可能已切换到特权用户。超时时不能从普通用户进程向它发送 KILL，
    # 也不能并发堆积后续读取。等同一次只读操作退出后丢弃慢样本。
    command = ["sudo", "-n", "--", "/usr/bin/cat", str(SOURCE)]
    with subprocess.Popen(command, stdout=subprocess.PIPE, text=True) as child:
        try:
            raw, _ = child.communicate(timeout=2)
        except subprocess.TimeoutExpired:
            child.communicate()
            return None
        if child.returncode:
            raise subprocess.CalledProcessError(child.returncode, command)
        return raw.strip()


def main():
    p = argparse.ArgumentParser()
    p.add_argument("output", type=Path)
    p.add_argument("--interval-ms", type=int, default=250)
    p.add_argument(
        "--authorized-cat",
        action="store_true",
        help="仅调用已有只读 sudo 许可，禁止交互和自动提权配置",
    )
    a = p.parse_args()
    directory = a.output.parent
    if (
        os.geteuid() == 0
        or directory.stat().st_uid != os.getuid()
        or directory.stat().st_mode & 0o077
    ):
        p.error("以普通用户运行，输出目录须为当前用户私有目录")
    if not 100 <= a.interval_ms <= 1500:
        p.error("采样周期支持 100 至 1500 ms")
    devices = list(Path("/sys/class/devfreq").glob("*npu*"))
    if len(devices) != 1:
        p.error("无法唯一绑定全局分核接口")
    boot = Path("/proc/sys/kernel/random/boot_id").read_text().strip()
    os.umask(0o077)
    slow = False
    while True:
        start = time.monotonic_ns() // 1000000
        raw = read_load(a.authorized_cat)
        now = time.monotonic_ns() // 1000000
        if not raw or now - start > 2000:
            if not slow:
                print("NPU 分核读取超时，丢弃慢样本并重试", file=sys.stderr, flush=True)
            slow = True
            time.sleep(a.interval_ms / 1000)
            continue
        slow = False
        packet = {
            "device": (devices[0] / "name").read_text().strip(),
            "boot_id": boot,
            "source": str(SOURCE),
            "raw": raw,
            "mono_ms": now,
            "read_ms": now - start,
            "ttl_ms": 3 * a.interval_ms,
        }
        tmp = directory / ("." + a.output.name + "." + str(os.getpid()))
        with tmp.open("x") as f:
            json.dump(packet, f)
        tmp.replace(a.output)
        print(json.dumps({k: v for k, v in packet.items() if k != "boot_id"}), flush=True)
        time.sleep(max(0.01, (start + a.interval_ms - now) / 1000))


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        pass
