"""A–G isolated vision trials, low-rate Linux counters and offline Trace checks."""

import argparse
from contextlib import closing
import hashlib
import itertools
import json
import os
from pathlib import Path
import platform
import random
import sqlite3
import statistics
import subprocess
import sys
import time
import uuid

ROOT = Path(__file__).resolve().parents[1]
HZ = os.sysconf("SC_CLK_TCK")
PAGE = os.sysconf("SC_PAGE_SIZE")


def process(pid, family, recurse=True):
    if pid in family:
        return
    root = Path("/proc") / str(pid)
    try:
        name, rest = (root / "stat").read_text().rsplit(") ", 1)
        fields = rest.split()
        if fields[0] == "Z":
            return
        family[pid] = (
            fields[19],
            name.split("(", 1)[1],
            int(fields[11]) + int(fields[12]),
            int(fields[21]) * PAGE,
        )
        if recurse:
            for p in (root / "task" / str(pid) / "children").read_text().split():
                process(int(p), family)
    except (OSError, IndexError, ValueError):
        pass


def counters(family):
    data = {}
    for pid, (start, *_) in family.items():
        root = Path("/proc") / str(pid)
        try:
            for task in (root / "task").iterdir():
                try:
                    info = (task / "status").read_text()
                    data[pid, start, task.name, "switches"] = sum(
                        int(line.split()[-1])
                        for line in info.splitlines()
                        if line.startswith(
                            ("voluntary_ctxt_switches:", "nonvoluntary_ctxt_switches:")
                        )
                    )
                    for line in (task / "sched").read_text().splitlines():
                        if line.startswith("se.statistics.nr_wakeups "):
                            data[pid, start, task.name, "wakeups"] = int(line.split()[-1])
                except OSError:
                    continue
            for line in (root / "io").read_text().splitlines():
                key, val = line.split(":")
                if key in ("read_bytes", "write_bytes"):
                    data[pid, start, "", key] = int(val)
        except OSError:
            continue
    return data


def system():
    cpus = {}
    for line in Path("/proc/stat").read_text().splitlines():
        if not line.startswith("cpu"):
            break
        name, *ticks = line.split()
        numbers = list(map(int, ticks[:8]))
        cpus[name] = sum(numbers), sum(numbers[3:5])
    net = {}
    for line in Path("/proc/net/dev").read_text().splitlines()[2:]:
        name, row = line.split(":")
        net[name.strip()] = [int(row.split()[i]) for i in (0, 8)]
    mem = {
        s.split(":")[0]: int(s.split()[1]) for s in Path("/proc/meminfo").read_text().splitlines()
    }
    temp = {}
    for node in Path("/sys/class/thermal").glob("thermal_zone*"):
        try:
            temp[(node / "type").read_text().strip()] = int((node / "temp").read_text()) / 1000
        except (ValueError, OSError):
            continue
    psi = {}
    for kind in ("cpu", "io", "memory"):
        try:
            psi[kind] = float(Path("/proc/pressure", kind).read_text().split()[1].split("=")[1])
        except (OSError, IndexError, ValueError):
            psi[kind] = None
    return dict(
        cpus=cpus,
        net=net,
        mem_pct=100 * (1 - mem["MemAvailable"] / mem["MemTotal"]),
        celsius=temp,
        psi=psi,
    )


def discover(pids):
    # Some RK kernels omit /proc/PID/task/TID/children. Scan once per window,
    # even for the off arm. Only re-read the known instances at each tick.
    parents = {}
    for path in Path("/proc").glob("[0-9]*/stat"):
        try:
            parents[int(path.parent.name)] = int(path.read_text().rsplit(") ", 1)[1].split()[1])
        except (OSError, ValueError, IndexError):
            continue
    family = set(pids)
    while True:
        new = {child for child, parent in parents.items() if parent in family} - family
        if not new:
            return family
        family.update(new)


def measure(pids, seconds, out, ssh=None, interval=1):
    tracked = discover(pids)

    def read():
        family = {}
        for pid in tracked:
            process(pid, family, False)
        if not set(pids) <= set(family):
            raise RuntimeError("监控进程已退出或无法访问")
        return family

    a = read()
    identities = {pid: v[0] for pid, v in a.items()}
    observers = set()
    for pid in a:
        try:
            if b"/adapters/ros2/adapter.py" in Path(f"/proc/{pid}/cmdline").read_bytes():
                observers.add(pid)
        except OSError:
            continue
    observer_total = 0
    before = counters(a)
    hosts = system()
    ssh_a = {}
    if ssh:
        process(ssh, ssh_a, False)
    begin = last = time.monotonic()
    total = agent_total = peak = agent_peak = rss = samples = missing = 0
    with out.open("x") as stream:
        while last - begin < seconds:
            time.sleep(max(0, begin + min(seconds, interval * (samples + 1)) - time.monotonic()))
            b = read()
            if any(v[0] != identities.get(pid) for pid, v in b.items()):
                raise RuntimeError("PID reused during measurement")
            now = time.monotonic()
            rates = {
                pid: (entry[2] - a[pid][2]) / HZ
                for pid, entry in b.items()
                if pid in a and a[pid][0] == entry[0]
            }
            missing += len(set(b) ^ set(a))
            elapsed = now - last
            cpu = sum(rates.values())
            agent = sum(x for pid, x in rates.items() if b[pid][1].startswith("robotscope-agen"))
            total += cpu
            agent_total += agent
            observer_total += sum(rates.get(p, 0) for p in observers)
            if elapsed >= 0.25:
                peak = max(peak, 100 * cpu / elapsed)
                agent_peak = max(agent_peak, 100 * agent / elapsed)
            size = sum(row[3] for row in b.values()) / 1048576
            rss = max(rss, size)
            stream.write(
                json.dumps(
                    dict(
                        seconds=now - begin,
                        cpu_pct=100 * cpu / elapsed,
                        agent_pct=100 * agent / elapsed,
                        rss_mib=size,
                        processes=b,
                    )
                )
                + "\n"
            )
            stream.flush()
            samples += 1
            a, last = b, now
    end = system()
    after = counters(a)
    duration = last - begin

    def delta(field):
        diffs = [after[k] - v for k, v in before.items() if k[-1] == field and k in after]
        return sum(diffs) if diffs else None

    cores = {
        k: 100 * (1 - (v[1] - hosts["cpus"][k][1]) / (v[0] - hosts["cpus"][k][0]))
        for k, v in end["cpus"].items()
        if k in hosts["cpus"] and v[0] > hosts["cpus"][k][0]
    }
    net = {
        k: [round((v[i] - hosts["net"][k][i]) / duration, 1) for i in range(2)]
        for k, v in end["net"].items()
        if k in hosts["net"]
    }
    ssh_b = {}
    if ssh:
        process(ssh, ssh_b, False)
    ssh_cpu = (
        100 * (ssh_b[ssh][2] - ssh_a[ssh][2]) / HZ / duration
        if ssh in ssh_a and ssh in ssh_b and ssh_a[ssh][0] == ssh_b[ssh][0]
        else None
    )
    return dict(
        window_s=duration,
        measured_names=sorted(v[1] for v in a.values()),
        board_monitor_cpu_pct=100 * total / duration,
        board_monitor_peak_pct=peak,
        observer_cpu_pct=100 * observer_total / duration,
        agent_cpu_pct=100 * agent_total / duration,
        agent_peak_pct=agent_peak,
        peak_rss_mib=rss,
        switches=delta("switches"),
        wakeups=delta("wakeups"),
        read_bytes=delta("read_bytes"),
        write_bytes=delta("write_bytes"),
        ssh_cpu_pct=ssh_cpu,
        changed_pids=missing,
        system_cpu_pct=cores,
        system_net_rx_tx_Bps=net,
        end_mem_pct=end["mem_pct"],
        psi=end["psi"],
        initial_temp=hosts["celsius"],
        final_temp=end["celsius"],
    )


def report(path, sid=None):
    sys.path.insert(0, str(ROOT / "server"))
    import traces
    from metrics import summarize

    with closing(sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True)) as con:
        con.execute("BEGIN")
        if not sid:
            latest = con.execute(
                "SELECT id FROM sessions ORDER BY started_ms DESC LIMIT 1"
            ).fetchone()
            if not latest:
                raise ValueError("数据库中尚无会话")
            sid = latest[0]
        elif not con.execute("SELECT 1 FROM sessions WHERE id=?", (sid,)).fetchone():
            raise ValueError("未知会话 " + sid)
        if not con.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name='spans'"
        ).fetchone():
            raise ValueError("此历史库没有 Trace 明细，可用 run history 查看原始遥测")
        result = []
        for dev, inst in con.execute("SELECT device,instance FROM devices WHERE session=?", (sid,)):
            key = (sid, dev, inst)
            where = " WHERE session=? AND device=? AND instance=?"
            query = "SELECT trace,payload FROM spans" + where + " ORDER BY trace"
            complete = total = 0
            series = {}
            for _, rows in itertools.groupby(con.execute(query, key), lambda r: r[0]):
                spans = [json.loads(row[1]) for row in rows]
                complete += int(traces.reconstruct(spans)["complete"])
                total += 1
                for s in spans:
                    p = s["pipeline"]
                    if (p, s["stage"]) in {
                        ("vision", "local_e2e"),
                        ("vision", "inference"),
                        ("planning", "execution"),
                        ("control", "execution"),
                    }:
                        name = p + "." + s["stage"]
                        series.setdefault(name, []).append(s["duration_ns"] / 1e6)
                        if p == "control":
                            for label in ("period_ms", "deadline_miss"):
                                v = s["attributes"].get(label)
                                if v is not None:
                                    series.setdefault(label, []).append(float(v))
            samples = depth = 0
            last = {}
            npu = {}
            observed = 0
            query = "SELECT payload FROM records" + where + " AND kind='sample' ORDER BY id"
            for row in con.execute(query, key):
                last = json.loads(row[0])
                d = last["data"]
                samples += 1
                depth = max(depth, d["agent"]["queue_depth"])
                n = (d.get("hardware") or {}).get("npu") or {}
                if (
                    n.get("quality") == "valid"
                    and n.get("sample_mono_ms")
                    and n.get("load_pct") is not None
                ):
                    npu[n["sample_mono_ms"]] = n["load_pct"]
                vision = (d.get("ros") or {}).get("vision") or {}
                if any(
                    t in vision
                    for t in (
                        "/robot_vision/results",
                        "/exploration/semantic_detections",
                        "/vision/performance",
                    )
                ):
                    observed += 1
            lo, hi, unique = con.execute(
                "SELECT min(seq), max(seq), count(DISTINCT seq) FROM records"
                + where
                + " AND kind='sample'",
                key,
            ).fetchone()
            agent = last.get("data", {}).get("agent", {})
            monitor = last.get("monitor", {})
            result.append(
                dict(
                    device=dev,
                    instance=inst,
                    samples=samples,
                    queue_peak=depth,
                    last_agent=agent,
                    npu_mean_pct=statistics.mean(npu.values()) if npu else None,
                    observed_vision_samples=observed,
                    trace_count=total,
                    complete=complete,
                    complete_ratio=complete / total if total else None,
                    telemetry_gap_ratio=1 - unique / (hi - lo + 1) if unique else None,
                    monitor=monitor,
                    deadline_miss=sum(series["deadline_miss"])
                    if "deadline_miss" in series
                    else None,
                    series={
                        k: {
                            x: y
                            for x, y in summarize(v).items()
                            if x in ("mean", "max", "n", "percentiles")
                        }
                        for k, v in series.items()
                    },
                )
            )
        return dict(session=sid, devices=result)


class Trial:
    def __init__(self, args, group):
        self.args, self.group = args, group
        self.sent = 0
        self.roots = []
        self.children = []

    def start(self, launch, board, folder, http, tcp):
        self.folder = folder
        self.launch = launch
        g = self.group
        if g == "A":
            return
        base = self.args.old_root if g in "BC" else ROOT
        os.environ["ROBOTSCOPE_BIN"] = str(base / "build" if g in "BC" else self.args.bin)
        os.environ["RS_RUNTIME"] = str(folder / "runtime")

        def run(label, *cmd, board_side=False):
            child = launch(label, [base / "scripts/run", *cmd])
            if board_side:
                self.roots.append(child.pid)
            self.children.append(child)

        service = [
            "--db",
            folder / "history.sqlite",
            "--port",
            str(http),
            "--telemetry-port",
            str(tcp),
        ]
        agent = ["--device", "bench", "--pid", str(board.pid)]
        if g != "B":
            run("server", "server", *service)
        if g in "BC":
            run(
                "observer",
                "ros",
                "--output",
                folder / "ros.json",
                "--compact-callbacks",
                "--business-topics",
                board_side=True,
            )
            agent += ["--ros-file", folder / "ros.json", "--config", base / "config/agent.json"]
            if g == "B":
                run("local", "local", *service, *agent, board_side=True)
            else:
                run(
                    "agent",
                    "agent",
                    "--config",
                    base / "config/agent.json",
                    *agent[:-2],
                    "--port",
                    str(tcp),
                    board_side=True,
                )
        else:
            mode = {"D": "lite", "E": "standard", "F": "diagnostic", "G": "lite"}[g]
            run(
                "edge",
                "remote",
                "--profile",
                mode,
                "--ros",
                "--port",
                str(tcp),
                *agent,
                *(["--seconds", str(self.args.seconds + 40)] if g == "F" else []),
                board_side=True,
            )
            if g == "G":
                cfg = json.loads((ROOT / "config/collection.json").read_text())
                cfg["topics"]["camera"]["name"] = "/robotscope_bench/camera"
                file = folder / "collection.json"
                file.write_text(json.dumps(cfg))
                run(
                    "bag",
                    "recording",
                    "--config",
                    file,
                    "--mode",
                    "full",
                    "--labels",
                    "isolated_fixture",
                    "--root",
                    folder / "bags",
                    "--session",
                    "fixed",
                )

    def measure(self):
        # A separate identical observer in every arm, including A. Never in the
        # detector or controller thread. Early start/end skew is recorded.
        self.monitor = self.launch(
            "sampler",
            [
                sys.executable,
                __file__,
                "sample",
                "--seconds",
                str(self.args.seconds),
                "--out",
                self.folder / "proc",
                *[v for p in self.roots for v in ("--pid", str(p))],
            ],
        )

    def finish(self):
        if self.monitor.wait(10) or any(child.poll() is not None for child in self.children):
            raise RuntimeError(f"trial interrupted, see {self.folder}")
        return json.loads((self.folder / "proc/summary.json").read_text())


def vision(a):
    import benchmark

    a.bin = Path(os.getenv("ROBOTSCOPE_BIN", ROOT / "build")).resolve()
    if a.old_root:
        a.old_root = a.old_root.resolve()
    if set(a.groups) & set("BC") and (
        not a.old_root or not (a.old_root / "build/robotscope-agent").is_file()
    ):
        raise ValueError("B/C 需要 --old-root 指向已独立构建的旧版 robotscope 目录")
    if "F" in a.groups and a.seconds > 560:
        raise ValueError("诊断组含启动余量，测量不超过 560 秒")
    os.environ.update(ROS_LOCALHOST_ONLY="1", ROS_DOMAIN_ID=str(a.domain))
    a.out.mkdir(parents=True, exist_ok=False)
    sha = lambda file: hashlib.sha256(file.read_bytes()).hexdigest()
    manifest = benchmark.config(benchmark.DEFAULT_CONFIG)["manifest"]
    model = (
        manifest.parent / json.loads(manifest.read_text())["rknn" if a.backend == "npu" else "onnx"]
    )
    result = dict(
        host=platform.machine(),
        kernel=platform.release(),
        backend=a.backend,
        transport="loopback",
        input_sha256=sha(ROOT.parent / "assets/meeting.jpg"),
        model_sha256=sha(model),
        agent_sha256=sha(a.bin / "robotscope-agent"),
        cpu_basis="one core = 100%",
        domain=a.domain,
        old_sha256=sha(a.old_root / "build/robotscope-agent")
        if set(a.groups) & set("BC")
        else None,
        governor=[
            p.read_text().strip()
            for p in sorted(
                Path("/sys/devices/system/cpu/cpufreq").glob("policy*/scaling_governor")
            )
        ],
        trials=[],
    )
    rand = random.Random(a.seed)
    for i in range(a.rounds):
        order = list(a.groups)
        rand.shuffle(order)
        for g in order:
            folder = a.out / f"{i + 1}-{g}"
            os.environ["ROBOTSCOPE_TRACE"] = "bench-" + uuid.uuid4().hex if g != "A" else ""
            trial = Trial(a, g)
            print("开始", folder, flush=True)
            data = benchmark.stage(a, g != "A", folder, trial)
            if g != "A":
                saved = report(folder / "history.sqlite")["devices"]
                if len(saved) != 1 or not saved[0]["samples"] or not saved[0]["trace_count"]:
                    raise RuntimeError(f"no telemetry or trace in {folder}")
                if not saved[0]["observed_vision_samples"] or not any(
                    n.startswith("robotscope-agen") for n in data["measured_names"]
                ):
                    raise RuntimeError(f"missing observer or agent measurements in {folder}")
                data["telemetry"] = saved[0]
            if g == "G":
                m = json.loads((folder / "bags/robot01/fixed/manifest.json").read_text())
                if m["state"] != "stopped":
                    raise RuntimeError(f"recording failed in {folder}")
                streams = json.loads((folder / "bags/robot01/fixed/recording.json").read_text())[
                    "streams"
                ]
                camera = streams["/robotscope_bench/camera"]
                if not camera["written"]:
                    raise RuntimeError("camera bag did not receive test frames")
                data["camera_recording"] = {
                    k: camera[k]
                    for k in (
                        "received",
                        "written",
                        "dropped",
                        "budget_dropped",
                        "dds_reported_lost",
                    )
                }
                data["bag_bytes"] = sum(p.stat().st_size for p in (folder / "bags").rglob("*.db3"))
            result["trials"].append(dict(group=g, round=i + 1, **data))
            (a.out / "summary.json").write_text(json.dumps(result, indent=2, allow_nan=False))
            print(
                g,
                "FPS",
                data["received_hz"],
                "P99",
                data["local_latency_p99"],
                "CPU",
                round(data["board_monitor_cpu_pct"], 2),
                flush=True,
            )


def main():
    p = argparse.ArgumentParser(description=__doc__)
    sub = p.add_subparsers(dest="action", required=True)
    for mode in ("vision", "sample"):
        parser = sub.add_parser(mode)
        parser.add_argument("--out", type=Path, required=True)
        parser.add_argument("--seconds", type=int, default=20)
        if mode == "vision":
            parser.add_argument("--groups", default="ADE")
            parser.add_argument("--rounds", type=int, default=1)
            parser.add_argument("--seed", type=int, default=123)
            parser.add_argument("--old-root", type=Path)
            parser.add_argument("--domain", type=int, default=209)
            parser.add_argument("--backend", choices=("npu", "cpu"), default="npu")
        else:
            parser.add_argument(
                "--pid", type=int, action="append", default=[], help="板端监控进程树根，可重复"
            )
            parser.add_argument("--ssh-pid", type=int)
            parser.add_argument("--interval", type=int, default=1)
    parser = sub.add_parser("report")
    parser.add_argument("--db", type=Path, required=True)
    parser.add_argument("--session")
    a = p.parse_args()
    if a.action == "report":
        print(json.dumps(report(a.db, a.session), indent=2, ensure_ascii=False))
        return
    a.out = a.out.resolve()
    if a.action == "sample":
        if (
            not 1 <= a.seconds <= 604800
            or not 1 <= a.interval <= 60
            or any(pid <= 1 for pid in a.pid)
            or (a.ssh_pid is not None and a.ssh_pid <= 1)
        ):
            p.error("invalid duration, pid or sampling interval")
        a.out.mkdir(parents=True, exist_ok=False)
        result = measure(a.pid, a.seconds, a.out / "proc.jsonl", a.ssh_pid, a.interval)
        (a.out / "summary.json").write_text(json.dumps(result, indent=2))
        print(json.dumps(result))
    else:
        if (
            not a.groups
            or set(a.groups) - set("ABCDEFG")
            or len(set(a.groups)) != len(a.groups)
            or not 1 <= a.rounds <= 30
            or not 5 <= a.seconds <= 3600
            or not 0 <= a.domain <= 232
        ):
            p.error("invalid groups, rounds, seconds or ROS domain")
        vision(a)


if __name__ == "__main__":
    try:
        main()
    except (
        OSError,
        ValueError,
        RuntimeError,
        ImportError,
        sqlite3.Error,
        subprocess.TimeoutExpired,
    ) as exc:
        sys.exit(str(exc))
