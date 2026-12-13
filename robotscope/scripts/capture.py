"""Local RK3576 convenience commands. No motion or service calls."""

import argparse
import json
import os
import select
import signal
import sqlite3
import subprocess
import sys
import tempfile
import time
from contextlib import ExitStack, closing
from pathlib import Path

BASE = Path(__file__).resolve().parent
ROOT = BASE.parent
RUN = ROOT / "scripts/run"
DATA = Path(os.environ.get("RS_TRACE_DIR", ROOT / "data/exploration-traces")).resolve()
PORT = os.environ.get("RS_HTTP_PORT", "9412")
TCP = os.environ.get("RS_TELEMETRY_PORT", "19411")
PATHS = [
    "--port",
    PORT,
    "--mission-root",
    ROOT.parent / "ros2_ws/exploration_runs",
    "--lab-root",
    ROOT / "docs/evidence/lab",
]
os.umask(0o077)


def query(db, sql):
    with closing(sqlite3.connect(db.resolve().as_uri() + "?mode=ro", uri=True, timeout=2)) as con:
        return con.execute(sql).fetchall()


def report(db):
    print("会话文件", db.resolve())
    print("会话状态", query(db, "SELECT state FROM sessions")[0][0])
    print("遥测样本", query(db, "SELECT count(*) FROM records WHERE kind='sample'")[0][0])
    groups = query(db, "SELECT pipeline, count(*) FROM spans GROUP BY pipeline")
    print("已保存 Trace 阶段数", dict(groups) if groups else "暂无有效样本")
    total = query(db, "SELECT sum(n) FROM trace_minutes WHERE metric='ros.callback_ms'")[0][0]
    if total is not None:
        print("ROS 2 回调统计样本数（含未保留的明细）", total)
    if not any(key != "ros" for key, _ in groups):
        print("尚无业务探针记录。请检查业务输入和业务终端的 Trace 环境。")


def record(npu, full):
    from fcntl import LOCK_EX, LOCK_NB, flock

    DATA.mkdir(parents=True, exist_ok=True)
    lock = (DATA / ".record.lock").open("a")
    try:
        flock(lock, LOCK_EX | LOCK_NB)
    except BlockingIOError:
        sys.exit("该采集器已在运行。可执行 trace status 查看。")
    name = "@" + os.environ["ROBOTSCOPE_TRACE"]

    def connected():
        return any(r.endswith(" " + name) for r in Path("/proc/net/unix").read_text().splitlines())

    if connected():
        sys.exit("该 Trace 通道已有采集器在使用。")
    # Only this command and its monitoring children inherit the lower priority.
    priority = os.nice(5)
    folder = Path(tempfile.mkdtemp(prefix=time.strftime("%Y%m%d-%H%M%S-"), dir=DATA))
    db = folder / "history.sqlite"
    cfg = folder / "latency.json"
    cfg.write_text(
        json.dumps({"max_spans": 500000, "detail_every": 1, "ros_detail_ms": 0 if full else 1000})
    )
    print(
        "监控进程 nice 值",
        priority,
        "·",
        "全量明细" if full else "高频话题聚合，异常前 60 秒、后 30 秒保留明细",
    )
    print("新建独立记录", db)
    print("ROS 域", os.environ["ROS_DOMAIN_ID"], "本机 Trace 通道", os.environ["ROBOTSCOPE_TRACE"])
    children = {}
    stopping = False

    def stop(*_):
        nonlocal stopping
        stopping = True

    for sig in (signal.SIGINT, signal.SIGTERM, signal.SIGHUP):
        signal.signal(sig, stop)

    def launch(label, args, **kwargs):
        child = subprocess.Popen(args, start_new_session=True, **kwargs)
        children[label] = child

        def end():
            if child.poll() is None:
                child.send_signal(signal.SIGINT if label == "ROS" else signal.SIGTERM)
                try:
                    child.wait(18)
                except subprocess.TimeoutExpired:
                    child.kill()
                    child.wait()
                    print(label, "未能正常退出，请检查数据完整性")
            if label == "Server" and child.returncode:
                print("服务退出码", child.returncode, "请检查数据库写入状态")
            if label == "ROS" and "Agent" in children and children["Agent"].poll() is None:
                # Allow the final ROS snapshot and publisher queue to reach the agent.
                time.sleep(1.25)

        cleanup.callback(end)
        return child

    def check():
        for name, process in list(children.items()):
            if process.poll() is not None:
                if name == "NPU":
                    print("分核辅助采样不可用，继续采集其他数据。")
                    del children[name]
                else:
                    sys.exit(name + " 已退出，请检查上方错误。")

    with ExitStack() as cleanup:
        read_fd, write_fd = os.pipe()
        with os.fdopen(read_fd, "rb") as read:
            with os.fdopen(write_fd, "wb"):
                launch(
                    "Server",
                    [
                        RUN,
                        "server",
                        *PATHS,
                        "--db",
                        db,
                        "--session-id",
                        folder.name,
                        "--telemetry-port",
                        TCP,
                        "--max-mib",
                        "2048",
                        "--latency-config",
                        cfg,
                        "--ready-fd",
                        str(write_fd),
                    ],
                    pass_fds=(write_fd,),
                )
            if not select.select([read], [], [], 12)[0] or read.read(1) != b"1":
                sys.exit(f"服务未就绪，未启动采集。请检查 {PORT} 和 {TCP} 端口。")
        if stopping:
            return
        if npu:
            snap = folder / "rknpu.json"
            os.environ["ROBOTSCOPE_RKNPU_SNAPSHOT"] = str(snap)
            command = [sys.executable, ROOT / "scripts/rknpu_snapshot.py", snap]
            if not os.access("/sys/kernel/debug/rknpu/load", os.R_OK):
                command.append("--authorized-cat")
            sampler = launch("NPU", command, stdout=subprocess.DEVNULL)
            # The agent samples immediately on startup. Wait for the first
            # atomic snapshot, but never block capture on an unavailable NPU.
            deadline = time.monotonic() + 1.25
            while not snap.exists() and sampler.poll() is None and time.monotonic() < deadline:
                if stopping:
                    return
                time.sleep(0.025)
        ros = folder / "ros.json"
        launch(
            "Agent",
            [
                RUN,
                "agent",
                "--config",
                ROOT / "config/agent.json",
                "--device",
                "RK3576",
                "--host",
                "127.0.0.1",
                "--port",
                TCP,
                "--ros-file",
                ros,
            ],
        )
        launch(
            "ROS",
            [
                RUN,
                "ros",
                "--business-topics",
                "--compact-callbacks",
                "--header-clock",
                "simulation",
                "--output",
                ros,
            ],
        )
        until = time.monotonic() + 22
        while not stopping:
            check()
            if (
                ros.exists()
                and connected()
                and db.exists()
                and query(db, "SELECT 1 FROM records WHERE kind='sample' LIMIT 1")
            ):
                break
            if time.monotonic() > until:
                sys.exit("缺少 Trace 通道、ROS 快照或遥测样本，检查上方日志。")
            time.sleep(0.2)
        if stopping:
            return
        tmp = folder / ".latest"
        tmp.symlink_to(folder.name)
        tmp.replace(DATA / "latest")
        print(f"采集就绪，打开 http://127.0.0.1:{PORT}/#latency")
        print("先结束业务，等快照保存完成，再在此终端按 Ctrl+C。")
        while not stopping:
            check()
            time.sleep(0.4)
        print("正在停止观察器并等待采集数据落盘…")
    report(db)
    print("回放命令", BASE / "trace", "history", folder.name)


def main():
    parser = argparse.ArgumentParser(description="本机 RobotScope 探索采集与历史查看")
    sub = parser.add_subparsers(dest="mode", required=True)
    capture = sub.add_parser("record")
    capture.add_argument(
        "--full", action="store_true", help="所有回调保留逐条明细，适合短时专项排查"
    )
    capture.add_argument("--npu", action="store_true", help="使用已有固定节点读取授权")
    for mode in ("history", "status"):
        sub.add_parser(mode).add_argument("session", nargs="?", default="latest")
    opt = parser.parse_args()
    if opt.mode == "record":
        record(opt.npu, opt.full)
        return
    db = (DATA / opt.session / "history.sqlite").resolve()
    if db.parent.parent != DATA or not db.is_file():
        sys.exit("没有找到该会话，请先执行 trace record，或指定已保存的会话目录名。")
    report(db)
    if opt.mode == "history":
        if (
            query(db, "SELECT state FROM sessions")[0][0] == "running"
            and (DATA / ".record.lock").exists()
        ):
            from fcntl import LOCK_EX, LOCK_NB, flock

            with (DATA / ".record.lock").open() as lock:
                try:
                    flock(lock, LOCK_EX | LOCK_NB)
                except BlockingIOError:
                    sys.exit(f"正在采集，请直接打开 http://127.0.0.1:{PORT}/#latency")
        print(f"只读回放 http://127.0.0.1:{PORT}/#latency")
        os.execv(RUN, [RUN, "history", *PATHS, "--db", db])


if __name__ == "__main__":
    main()
