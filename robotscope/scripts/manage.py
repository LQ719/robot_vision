"""Private per-user supervisors. Signal only the verified supervisor via pidfd."""

import argparse
import fcntl
import ipaddress
import json
import os
from pathlib import Path
import resource
import select
import shutil
import signal
import subprocess
import sys
import time

ROOT = Path(__file__).resolve().parents[1]
RUN = ROOT / "scripts/run"
SELF = Path(__file__).resolve()
RUNTIME = Path(
    os.getenv(
        "RS_RUNTIME", Path(os.getenv("XDG_RUNTIME_DIR", "/dev/shm")) / f"robotscope-{os.getuid()}"
    )
)
ROLES = ("remote", "standalone", "recording", "server", "local")
PROFILES = ("lite", "standard", "diagnostic")


def path(role):
    return RUNTIME / (role + ".pid")


def ticks(pid):
    return Path(f"/proc/{pid}/stat").read_text().rsplit(")", 1)[-1].split()[19]


def manage(role, stop):
    try:
        owner = json.loads(path(role).read_text())
        pid = owner["pid"]
        fd = os.pidfd_open(pid)
    except (FileNotFoundError, ProcessLookupError):
        print(role, "未运行")
        return
    try:
        argv = Path(f"/proc/{pid}/cmdline").read_bytes().split(b"\0")
        if argv[1:2] == [b"-u"]:
            del argv[1]
        if (
            owner["start"] != ticks(pid)
            or argv[1:3] != [os.fsencode(SELF), role.encode()]
            or Path(f"/proc/{pid}").stat().st_uid != os.getuid()
        ):
            raise ValueError(f"{role} PID 归属不符，未发送信号")
        if stop:
            signal.pidfd_send_signal(fd, signal.SIGTERM)
            if not select.select([fd], [], [], 45)[0]:
                raise RuntimeError("仍在退出或刷盘，请检查日志")
            print(role, "已停止")
        else:
            print(role, json.dumps(owner, ensure_ascii=False))
            if role in ("remote", "standalone"):
                status = json.loads((RUNTIME / (role + ".json")).read_text())
                print(
                    json.dumps(
                        {k: status[k] for k in ("device", "seq", "agent", "faults")},
                        ensure_ascii=False,
                    )
                )
    finally:
        os.close(fd)


def little_cores():
    cpus = os.sched_getaffinity(0)
    for field in ("cpu_capacity", "cpufreq/cpuinfo_max_freq"):
        try:
            values = {
                i: int(Path(f"/sys/devices/system/cpu/cpu{i}/{field}").read_text()) for i in cpus
            }
        except (OSError, ValueError):
            continue
        if min(values.values()) > 0 and len(set(values.values())) > 1:
            return {i for i, v in values.items() if v == min(values.values())}
    raise ValueError("无法从可用核拓扑识别小核，省略 --small-cores 后重试")


def edge(role, args):
    p = argparse.ArgumentParser(
        prog="run " + role, description="仅管理监控进程，默认 Lite。按 Ctrl+C 停止"
    )
    if role == "remote":
        p.add_argument("--profile", choices=PROFILES, default="lite")
        p.add_argument("--host", type=ipaddress.IPv4Address, help="覆盖配置中的数字 IPv4")
        p.add_argument("--port", type=int, help="覆盖配置中的遥测端口")
        p.add_argument("--seconds", type=int, help="Diagnostic 时限，默认 60 秒，最多 600 秒")
    p.add_argument("--device", default=os.uname().nodename)
    p.add_argument("--config", type=Path)
    p.add_argument("--ros", action="store_true", help="启动同域只读观察器")
    p.add_argument("--subscriptions", type=Path)
    p.add_argument("--npu", action="store_true", help="用已有的只读授权采分核快照")
    p.add_argument("--small-cores", action="store_true")
    p.add_argument("--pid", type=int, action="append", default=[])
    p.add_argument("--critical-pid", type=int, action="append", default=[])
    a = p.parse_args(args)
    profile = getattr(a, "profile", "lite")
    if (a.subscriptions and not a.ros) or (
        getattr(a, "port", None) is not None and not 1 <= a.port <= 65535
    ):
        p.error("检查端口，--subscriptions 需要 --ros")
    if getattr(a, "seconds", None) is not None and (
        profile != "diagnostic" or not 1 <= a.seconds <= 600
    ):
        p.error("--seconds 仅适用于 diagnostic，范围 1..600")
    if a.small_cores:
        os.sched_setaffinity(0, little_cores())
    if os.getpriority(os.PRIO_PROCESS, 0) < 5:
        os.setpriority(os.PRIO_PROCESS, 0, 5)
    if shutil.which("ionice"):
        subprocess.run(["ionice", "-c", "3", "-p", str(os.getpid())], check=False)
    status = RUNTIME / (role + ".json")
    snapshot = RUNTIME / (role + "-ros.json")
    settings = json.loads((a.config or ROOT / f"config/{profile}.json").read_text())
    if not isinstance(settings, dict):
        p.error("Agent 配置必须是对象")
    settings["standalone"] = role == "standalone"
    if role == "standalone":
        os.environ.pop("ROBOTSCOPE_TRACE", None)
    else:
        os.environ.setdefault(
            "ROBOTSCOPE_TRACE",
            f"rs-{os.getuid()}-exploration-{os.environ.get('ROS_DOMAIN_ID', '0')}",
        )
        if a.host is not None:
            settings["host"] = str(a.host)
        if a.port is not None:
            settings["port"] = a.port
    if profile == "diagnostic":
        duration = a.seconds or 60
        os.environ["ROBOTSCOPE_SCHED_SECONDS"] = str(duration)
        settings["diagnostic_seconds"] = duration
        # Each diagnostic child gets a hard CPU-time ceiling as well as wall time.
        cap = max(3, duration // 4)
        resource.setrlimit(resource.RLIMIT_CPU, (cap, cap + 1))
    else:
        os.environ.pop("ROBOTSCOPE_SCHED_SECONDS", None)
    # 探索状态约 1 Hz。为板端观察器和浏览器刷新各留出时间，避免有效数据
    # 在两次上报间超过 2 秒。保持进程、磁盘等较重的采集周期及自定义配置。
    if a.ros and profile == "lite" and not a.config and settings.get("interval_ms") == 1000:
        settings["interval_ms"] = 500
        for key in ("process_every", "network_every", "disk_every", "thermal_every",
                    "hardware_every", "fd_every", "discover_every"):
            if key in settings:
                settings[key] *= 2
    # 降频后单次遥测间隔可达 8 s，不能复用上一包已过 4.5 s TTL 的分核快照。
    if a.npu:
        settings["hardware_every"] = 1
    file = RUNTIME / (role + "-config.json")
    file.write_text(json.dumps(settings))
    status.unlink(missing_ok=True)
    agent = [RUN, "agent", "--config", file, "--device", a.device, "--status-file", status]
    for flag, numbers in (("--pid", a.pid), ("--critical-pid", a.critical_pid)):
        for pid in numbers:
            agent.extend([flag, str(pid)])
    commands = {"agent": agent}
    if a.ros:
        snapshot.unlink(missing_ok=True)
        policy = a.subscriptions or ROOT / (
            "config/ros-lite.json" if profile == "lite" else "config/ros-standard.json"
        )
        agent.extend(["--ros-file", snapshot])
        commands["observer"] = [
            RUN,
            "ros",
            "--output",
            snapshot,
            "--business-topics",
            "--subscriptions",
            policy,
            "--agent-status",
            status,
            "--remote-stats",
            "--compact-callbacks",
        ]
    if a.npu:
        path = RUNTIME / (role + "-npu.json")
        os.environ["ROBOTSCOPE_RKNPU_SNAPSHOT"] = str(path)
        commands["npu"] = [
            sys.executable,
            ROOT / "scripts/rknpu_snapshot.py",
            path,
            "--interval-ms",
            "1500",
        ]
        if not os.access("/sys/kernel/debug/rknpu/load", os.R_OK):
            commands["npu"].append("--authorized-cat")
    print(role, profile, "Trace", os.getenv("ROBOTSCOPE_TRACE", "关闭"), "状态", status, flush=True)
    return commands, status, snapshot if a.ros else None


def supervise(role, args, notify):
    lock = (RUNTIME / (role + ".lock")).open("a")
    try:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        raise RuntimeError(role + " 已启动，请先执行 run status")
    children = {}
    stopping = False
    ready = False
    status = snapshot = None
    if role in ("remote", "standalone"):
        commands, status, snapshot = edge(role, args)
    else:
        commands = {
            role: [RUN, "collection", "record", *args]
            if role == "recording"
            else [RUN, role, *args]
        }
    if "--help" in args or "-h" in args:
        return subprocess.call(commands[role])

    def stop(*_):
        nonlocal stopping
        stopping = True

    for sig in (signal.SIGINT, signal.SIGTERM, signal.SIGHUP):
        signal.signal(sig, stop)
    read, write = os.pipe2(os.O_NONBLOCK | os.O_CLOEXEC)
    signal.set_wakeup_fd(write)
    signal.signal(signal.SIGCHLD, lambda *_: None)
    rc = 0
    probe = ack = None
    if role in ("server", "local", "recording"):
        probe, ack = os.pipe()
        commands[role].extend(["--ready-fd", str(ack)])
    try:
        for name, cmd in commands.items():
            if stopping:
                break
            children[name] = subprocess.Popen(
                cmd,
                start_new_session=True,
                pass_fds=() if ack is None else (ack,),
                stdout=subprocess.DEVNULL if name == "npu" else None,
            )
            if ack is not None:
                os.close(ack)
                ack = None
        started = time.monotonic()
        while not stopping:
            for name, child in list(children.items()):
                if child.poll() is None:
                    continue
                if name == "npu":
                    print("分核采样不可用，继续采集其他指标", flush=True)
                    del children[name]
                    continue
                rc = child.returncode
                if rc or (name == "observer" or not ready):
                    print(name, "退出", rc, file=sys.stderr)
                    rc = 1
                stopping = True
            if stopping:
                break
            elapsed = time.monotonic() - started
            if probe is not None and select.select([probe], [], [], 0)[0]:
                if os.read(probe, 1) != b"1":
                    raise RuntimeError(role + " 未就绪，请检查端口、配置和依赖")
                os.close(probe)
                probe = None
            if (
                not ready
                and probe is None
                and (not status or status.exists())
                and (not snapshot or snapshot.exists())
            ):
                owner = dict(
                    pid=os.getpid(),
                    start=ticks(os.getpid()),
                    children={k: v.pid for k, v in children.items()},
                    log=str(RUNTIME / (role + ".log")) if notify is not None else "terminal",
                )
                tmp = path(role).with_suffix(".tmp")
                tmp.write_text(json.dumps(owner))
                tmp.replace(path(role))
                ready = True
                if notify is not None:
                    os.write(notify, b"1")
                    os.close(notify)
            if not ready and elapsed > 15:
                raise RuntimeError(role + " 启动超时")
            if select.select([read], [], [], None if ready else 0.1)[0]:
                os.read(read, 4096)
    finally:
        for name, child in reversed(list(children.items())):
            if child.poll() is None:
                child.send_signal(signal.SIGINT if name == "observer" else signal.SIGTERM)
                try:
                    child.wait(timeout=30 if name in ("recording", "server") else 10)
                except subprocess.TimeoutExpired:
                    print(name, "退出超时，检查未落盘数据", file=sys.stderr)
                    child.kill()
                    child.wait()
                    rc = 1
        for fd in (probe, ack):
            if fd is not None:
                os.close(fd)
        signal.set_wakeup_fd(-1)
        os.close(read)
        os.close(write)
        path(role).unlink(missing_ok=True)
        lock.close()
    return rc


def start(role, args):
    file = RUNTIME / (role + ".log")
    read, write = os.pipe()
    with os.fdopen(read, "rb") as ready:
        if file.exists() and file.stat().st_size > 1 << 20 and not path(role).exists():
            file.replace(file.with_suffix(".previous.log"))
        with os.fdopen(write, "wb"), file.open("ab") as log:
            child = subprocess.Popen(
                [sys.executable, "-u", SELF, role, *args],
                stdin=subprocess.DEVNULL,
                stdout=log,
                stderr=log,
                start_new_session=True,
                pass_fds=(write,),
                env=dict(os.environ, RS_NOTIFY_FD=str(write)),
            )
        if not select.select([ready], [], [], 19)[0] or ready.read(1) != b"1":
            if child.poll() is None:
                child.terminate()
            raise RuntimeError(f"启动失败或已在运行，查看 {file}")
    print(role, "管理 PID", child.pid, "日志", file)


def main():
    os.umask(0o077)
    RUNTIME.mkdir(mode=0o700, parents=True, exist_ok=True)
    if (
        RUNTIME.is_symlink()
        or RUNTIME.stat().st_uid != os.getuid()
        or RUNTIME.stat().st_mode & 0o077
    ):
        raise ValueError("运行目录须为当前用户私有目录")
    cmd, *args = sys.argv[1:]
    if cmd in ("status", "stop", "start"):
        p = argparse.ArgumentParser(prog="run " + cmd)
        if cmd == "start":
            p.add_argument("role", choices=ROLES)
            p.add_argument("options", nargs=argparse.REMAINDER)
            a = p.parse_args(args)
            if "--help" in a.options or "-h" in a.options:
                return supervise(a.role, a.options, None)
            return start(a.role, a.options)
        p.add_argument(
            "role", choices=ROLES + ("all",), nargs="?" if cmd == "status" else None, default="all"
        )
        role = p.parse_args(args).role
        for key in ROLES if role == "all" else [role]:
            manage(key, cmd == "stop")
        return
    notify = os.environ.pop("RS_NOTIFY_FD", None)
    return supervise(cmd, args, int(notify) if notify is not None else None)


if __name__ == "__main__":
    try:
        sys.exit(main())
    except (ValueError, RuntimeError, OSError, KeyError, TypeError) as exc:
        sys.exit(str(exc))
