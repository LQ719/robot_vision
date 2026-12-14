"""Follow published room reports over a single PC-initiated OpenSSH connection."""
import argparse
import fcntl
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import time
from urllib.request import urlopen

if Path(__file__).is_file():
    sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "server"))
from archive_io import Files, MIB  # noqa: E402
from mission_sync import LIMITS, ROOM, SNAPSHOT, MissionSync, receive, ssh_command  # noqa: E402

DEFAULT_ROOT = Path(__file__).resolve().parents[2] / "ros2_ws/exploration_runs"
CONFIG = Path(__file__).resolve().parents[1] / "data/mission-sync.json"


def publication(root):
    # publish_latest replaces this symlink only after the complete report has been written.
    try:
        target = (root / "latest-room-summary.png").readlink()
        if len(target.parts) != 2 or target.name != ROOM or not SNAPSHOT.fullmatch(target.parts[0]):
            return None
        info = (root / target).lstat()
    except FileNotFoundError:
        return None
    return target.parts[0], info.st_mtime_ns, info.st_ino


def send(root, stream, once=False):
    files = Files(root)
    previous = None
    heartbeat = time.monotonic() + 20
    while True:
        key = publication(files.root)
        if key and key != previous:
            mid = key[0]
            data = {}
            for name, limit in LIMITS.items():
                try:
                    data[name] = files.read(f"{mid}/{name}", limit * MIB)
                except FileNotFoundError:
                    if name in ("summary.yaml", ROOM):
                        raise
            if publication(files.root) != key:
                continue
            header = {"id": mid, "sizes": {name: len(body) for name, body in data.items()}}
            stream.write(json.dumps(header).encode() + b"\n")
            for body in data.values():
                stream.write(body)
            stream.flush()
            previous = key
        if once:
            if previous is None:
                raise ValueError("尚无已发布的房间统计图")
            return
        # Detect an SSH client that has gone away, even if no further mission is run.
        if time.monotonic() >= heartbeat:
            stream.write(b"\n")
            stream.flush()
            heartbeat = time.monotonic() + 20
        time.sleep(2)


def dashboard(port):
    with urlopen(f"http://127.0.0.1:{port}/api/status", timeout=5) as response:
        return json.load(response)


def attach(args):
    """Bridge a pre-upgrade server only until its current live session ends."""
    with CONFIG.with_suffix(".lock").open("a") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            return
        sync = MissionSync(args.mission_root, CONFIG)
        try:
            while CONFIG.is_file() and dashboard(args.port)["session"] == args.attach_session:
                sync.poll()
                time.sleep(2)
        finally:
            sync.close()


def enable_auto(args):
    status = dashboard(args.port)
    if status.get("mode") != "live" or not status.get("session"):
        raise ValueError("请先启动实时监控服务并指定其网页端口")
    root = Path(status["settings"]["mission_root"]).resolve()
    # The probe checks the sender and non-interactive login without requiring a completed run.
    probe = ssh_command(args.board, args.board_project, batch=True)
    probe[-1] += " --help"
    if subprocess.run(probe, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, timeout=20).returncode:
        raise ValueError("请检查板端脚本路径及电脑端 SSH 免交互登录，未修改自动同步配置")
    settings = dict(
        board=args.board, board_project=str(args.board_project), mission_root=str(root)
    )
    CONFIG.parent.mkdir(exist_ok=True, parents=True)
    with tempfile.TemporaryDirectory(dir=CONFIG.parent) as stage:
        path = Path(stage) / CONFIG.name
        path.write_text(json.dumps(settings) + "\n")
        path.chmod(0o600)
        path.replace(CONFIG)
    if "mission_sync" not in status["settings"]:
        # Running Python code cannot be replaced on disk. A later start owns its own worker.
        with CONFIG.with_suffix(".log").open("a") as log:
            subprocess.Popen(
                [sys.executable, __file__, "--attach-session", status["session"],
                 "--port", str(args.port), "--mission-root", root],
                stdin=subprocess.DEVNULL, stdout=log, stderr=log, start_new_session=True,
            )
    print(f"已开启自动同步。实时服务启动时将从 {args.board} 同步最新任务到 {root}。")
    print(f"请刷新一次 http://127.0.0.1:{args.port}/#exploration ，选择“自动跟随最新任务”。")


def follow(args):
    root = args.mission_root or Path(dashboard(args.port)["settings"]["mission_root"])
    print(f"PC 任务归档目录 {root}", flush=True)
    ssh = ssh_command(args.board, args.board_project, once=args.once)
    connected = False
    while True:
        with subprocess.Popen(ssh, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE) as proc:
            try:
                while mid := receive(root, proc.stdout):
                    connected = True
                    print(f"已同步 {mid}", flush=True)
                    if args.once:
                        return
                rc = proc.wait()
                if args.once or rc != 255 or not connected:
                    raise SystemExit(f"同步已结束，SSH 退出码 {rc}")
                connected = False
            except EOFError:
                if args.once:
                    raise
            finally:
                if proc.poll() is None:
                    proc.terminate()
        print("连接中断，10 秒后重新连接", file=sys.stderr)
        time.sleep(10)


def main():
    parser = argparse.ArgumentParser(description="从鲁班猫自动同步最新房间统计图及配套地图")
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--board", help="PC 使用的 SSH 目标，例如 cat@板端地址")
    mode.add_argument("--send", action="store_true", help=argparse.SUPPRESS)
    mode.add_argument("--attach-session", help=argparse.SUPPRESS)
    mode.add_argument("--disable-auto", action="store_true", help="关闭随实时服务启动的归档同步")
    parser.add_argument("--enable-auto", action="store_true", help="随电脑端实时服务自动同步任务图")
    parser.add_argument("--port", type=int, default=9410, help="PC 上的 RobotScope 网页端口")
    parser.add_argument("--mission-root", type=Path, help="指定本地归档目录，默认读取网页服务的配置")
    parser.add_argument("--board-project", type=Path, default=Path("robot_vision"), help="板端工程目录")
    parser.add_argument("--once", action="store_true", help="仅同步一次最新归档")
    args = parser.parse_args()
    if args.enable_auto and (not args.board or args.once or args.mission_root):
        parser.error("--enable-auto 需要 --board，自动读取网页服务的归档目录，不能与 --once 同用")
    try:
        if args.enable_auto:
            enable_auto(args)
        elif args.disable_auto:
            CONFIG.unlink(missing_ok=True)
            print("已关闭任务自动同步，现有归档保留。")
        elif args.attach_session:
            attach(args)
        elif args.send:
            send(args.mission_root or DEFAULT_ROOT, sys.stdout.buffer, args.once)
        else:
            follow(args)
    except KeyboardInterrupt:
        pass
    except BrokenPipeError:
        pass
    except (OSError, ValueError, KeyError, EOFError, subprocess.TimeoutExpired) as exc:
        sys.exit(f"同步失败，{exc}")


if __name__ == "__main__":
    main()
