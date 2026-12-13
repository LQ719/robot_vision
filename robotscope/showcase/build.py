"""Freeze the reviewed RK3576 interview session into a read-only, offline Dashboard."""

import argparse
import base64
import gzip
import hashlib
import html
import json
import posixpath
import re
import sqlite3
import sys
from collections import defaultdict
from contextlib import closing
from pathlib import Path
from tempfile import TemporaryDirectory

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
PROJECT = ROOT.parent
DASHBOARD = ROOT / "dashboard"
sys.path.insert(0, str(ROOT / "server"))
import correlation
import metrics
import profiler
import retention
import traces
from collection_view import Collections
from experiments import Experiments, Lab
from missions import Missions
from query import query

REVIEWED = json.loads((HERE / "reviewed.json").read_text())
SESSION = REVIEWED["legacy"]["session"]
MISSION = "completed-1796965368311312355-2418"
DEVICE = "RK3576-benchmark"
# Only publish the measurement chosen for the portfolio. Never scan other databases.
DISTRIBUTIONS = [
    "cpu",
    "mem",
    "rtt",
    "npu",
    "/robot_vision/results inference_ms",
    "/vision/performance inference_ms",
    "/robot_vision/results detection_fps",
    "/robot_vision/results local_arrival_to_result_ms",
]
# Restrict exports to known public project reports that the views actually use.
REPORTS = {
    "training": [
        "results.csv",
        "test_metrics.json",
        "BoxPR_curve.png",
        "confusion_matrix.png",
    ],
    "patrol": ["survey-summary.json", "semantic-odom.png"],
    "bench": [
        "benchmark-rk3576.json",
        "collection-rk3576.json",
        "dashboard-v2.1/verification.json",
    ],
    "algorithm": [
        "room-comparison.csv",
        "room-accuracy.json",
        "scene-comparison.csv",
        "braking-comparison.csv",
        "parameter-comparison.csv",
    ],
}
PRIVATE = re.compile(
    r"/(?:tmp|home|root|Users|var/run|run/user|mnt|media)/[^\s，。；'\"<>]+"
    r"|(?<![\d.])(?:\d{1,3}\.){3}\d{1,3}(?![\d.])"
    r"|(?:[\da-f]{2}:){5}[\da-f]{2}"
    r"|(?:gh[pousr]_|github_pat_)[A-Za-z0-9_]{15,}|-----BEGIN [A-Z ]*PRIVATE KEY",
    re.IGNORECASE,
)
DROP = {
    "boot_id",
    "cmdline",
    "command_lines",
    "ros_file",
    "ips",
    "adapter_id",
    "gid",
    "address",
    "addresses",
    "token",
    "hostname",
    "mac",
    "port",
    "password",
    "secret",
}


def clean(value):
    if isinstance(value, dict):
        return {k: clean(v) for k, v in value.items() if k.lower() not in DROP}
    if isinstance(value, list):
        return [clean(v) for v in value]
    if isinstance(value, str):
        return PRIVATE.sub("〔已隐去〕", value)
    return value


def encode(obj):
    return json.dumps(obj, ensure_ascii=False, allow_nan=False, separators=(",", ":"))


def asset(data, key, content):
    name, mime, raw = content
    if not mime.startswith("image/"):
        raw = PRIVATE.sub("〔已隐去〕", raw.decode("utf8")).encode()
    data["assets"][key] = [name, mime, base64.b64encode(raw).decode("ascii")]


def review(db):
    wal = Path(str(db) + "-wal")
    if wal.exists() and wal.stat().st_size > 32:
        raise ValueError("数据库尚有未合并的写入")
    with db.open("rb") as f:
        h = hashlib.sha256()
        for block in iter(lambda: f.read(1048576), b""):
            h.update(block)
    for doc in REVIEWED.values():
        if doc["sha256"] == h.hexdigest():
            return doc
    raise ValueError("数据库未经审核或内容已变化，禁止导出")


def telemetry(con, reviewed=REVIEWED["legacy"]):
    sid = reviewed["session"]
    con.row_factory = sqlite3.Row
    sessions = query(con, "sessions", {"stats": "1"})
    if (
        len(sessions) != 1
        or sessions[0]["id"] != sid
        or sessions[0]["samples"] != reviewed["samples"]
    ):
        raise ValueError("仅允许完整匹配已审核的视觉会话")
    devices = query(con, "devices", {"session": sid})
    if (
        len(devices) != 1
        or devices[0]["device"] != DEVICE
        or devices[0]["instance"] != reviewed["instance"]
        or sessions[0]["incidents"]
    ):
        raise ValueError("归档与公开演示范围不一致")
    scope = dict(session=sid, device=DEVICE, instance=devices[0]["instance"])
    samples = query(con, "window", scope)["records"]
    if len(samples) != reviewed["samples"] or any(
        (
            r["data"]["hardware"]["npu"].get("quality")
            != ("valid" if reviewed == REVIEWED["v31"] else "legacy_unreliable")
        )
        for r in samples
    ):
        raise ValueError("采样数量或 NPU 数据质量与审核不符")
    events = query(con, "events", {**scope, "limit": 500})
    # Eliminate free-form logs from telemetry. Keep the type and time for replay.
    for record in samples:
        data = record["data"]
        data.get("ros", {}).pop("events", None)
        for item in [*data.get("events", []), *record.get("events", [])]:
            if item["type"] == "rosout":
                item["detail"] = "ROS 2 日志正文未公开"
    for event in events:
        if event["type"] == "rosout":
            event["detail"] = "ROS 2 日志正文未公开"
    # The reviewed clips are short. Precompute each nonempty closed sample range.
    # Reuse the server's exact CPU, process, time-weighted and histogram logic.
    ranges = {}
    for i, first in enumerate(samples):
        for last in samples[i:]:
            args = {**scope, "from": first["received_ms"], "to": last["received_ms"]}
            ranges[f"{first['id']}-{last['id']}"] = dict(
                summary=query(con, "summary", args),
                lifecycles=query(con, "lifecycles", args),
                distributions={
                    m: query(con, "distribution", {**args, "metric": m}) for m in DISTRIBUTIONS
                },
            )
    latest = []
    for (at,) in con.execute("SELECT DISTINCT received_ms FROM records ORDER BY received_ms"):
        latest += query(con, "latest", {**scope, "to": at})
    with TemporaryDirectory() as tmp:
        collection = Collections(Path(tmp), False, "robot01", "simulation").view(
            telemetry_session=sid
        )
    return dict(
        sessions=sessions,
        devices=devices,
        samples=samples,
        latest=latest,
        events=events,
        timeline=query(con, "timeline", scope),
        ranges=ranges,
        collection=collection,
        metrics=dict(metrics=metrics.REGISTRY, aliases=metrics.ALIASES),
        reviewed=reviewed,
        profile=profiles(con, scope, reviewed),
    )


def profiles(con, scope, reviewed):
    # Same interval validation, P50 baseline, grouping and nearest snapshot as the live server.
    model = profiler.profile(con, {**scope, "context": "resource"})
    by_trace = defaultdict(list)
    spans = traces.read(con, scope)
    if (
        len(spans) != reviewed["spans"]
        or model["truncated"]
        or len(model["points"]) != reviewed["frames"]
        or model["normal"]["seq"] != reviewed["reference"]
        or model["tail"][0]["seq"] != reviewed["slow"]
    ):
        raise ValueError("追踪范围与已审核片段不符")
    for s in spans:
        by_trace[s["trace_id"]].append(s)
    chains = {key: traces.reconstruct(rows) for key, rows in by_trace.items()}
    evidence = {
        s["span_id"]: correlation.evidence(con, {**scope, "span": s["span_id"]}, [s])
        for s in spans
    }
    series = {}
    for group in model["groups"]:
        key = (
            group["pipeline"],
            group["process"],
            group["model"],
            group["backend"],
            group["topic"],
            group["run"],
        )
        points = defaultdict(list)
        for s in spans:
            if profiler.identity(s) == key:
                for mid, value in profiler.values(s):
                    points[mid].append(profiler.point(s, value if metrics.number(value) else None))
        series[group["id"]] = points
    return dict(
        model=model,
        series=series,
        chains=chains,
        evidence=evidence,
        minutes=retention.minutes(con, scope, 64),
    )


def reports(data):
    lab = Lab(ROOT / "docs/evidence/lab")
    data["lab"] = lab.catalog()
    data["runs"] = {d["id"]: lab.load(d["id"]) for d in data["lab"]}
    experiments = Experiments(PROJECT)
    data["experiments"] = []
    data["tables"] = {}
    for group in experiments.catalog():
        kind = group["id"]
        if kind not in REPORTS:
            continue
        group["files"] = [r for r in group["files"] if r["name"] in REPORTS[kind]]
        data["experiments"].append(group)
        for name in REPORTS[kind]:
            key = kind + "/" + name
            if name.endswith((".csv", ".json")):
                data["tables"][key] = experiments.data(kind, name)
            asset(data, key, experiments.asset(kind, name))
    missions = Missions(PROJECT / "ros2_ws/exploration_runs")
    data["missions"] = [m for m in missions.catalog() if m["id"] == MISSION]
    data["mission"] = m = missions.load(MISSION)
    for kind in ["map", "room", "trajectory"]:
        if kind == "map" or any(f["id"] == kind for f in m["files"]):
            asset(data, kind, missions.asset(MISSION, kind))
    for obj in m["objects"]:
        if obj.get("view", {}).get("available"):
            asset(
                data,
                "photo/" + str(obj["id"]),
                missions.asset(MISSION, "photo", obj["id"]),
            )
    m["files"] = [
        f
        for f in m["files"]
        if f["id"] in {"map", "room", "trajectory"} and f["id"] in data["assets"]
    ]
    # Only the web projection, never the full raw JSONL, images or a directory tree.
    frames = []
    offset = 0
    while offset is not None:
        page = missions.detections(MISSION, offset, 32)
        frames.extend(page["frames"])
        offset = page["next_offset"]
    data["frames"] = frames


def replace(text, old, new):
    if text.count(old) != 1:
        raise ValueError(f"Dashboard 模板已变化，请检查 {old[:70]}")
    return text.replace(old, new)


def modules():
    result = {}
    for path in sorted(DASHBOARD.rglob("*.js")):
        name = path.relative_to(DASHBOARD).as_posix()
        code = path.read_text()
        if name == "core/api.js":
            code = (HERE / "replay.js").read_text()
        elif name == "app.js":
            code = replace(
                code,
                '  const css = el("link");\n  css.rel = "stylesheet";\n  css.href = "/workbench.css";\n  document.head.append(css);',
                "",
            )
            code = replace(code, "        : S.tab,", '        : "network",')
            code = replace(
                code,
                'bootstrap().catch((e) => problem("startup", e.message));',
                'bootstrap().then(setupShowcase).catch((e) => problem("startup", e.message));',
            )
            code += "\n" + (HERE / "guide.js").read_text()
        elif name == "pages/missions.js":
            code = 'import { publicAsset } from "../core/api.js";\n' + replace(
                code,
                'return "/api/" + endpoint + "?" + new URLSearchParams(args);',
                "return publicAsset(endpoint, args);",
            )
        elif name == "pages/experiments.js":
            code = replace(code, 'location.href = asset("experiment-asset", {', "saveAsset({")
            code = replace(code, 'text: "下载原件"', 'text: "下载公开版"')
            code += """\nfunction saveAsset(args) {
              const a = document.createElement("a");
              a.href = asset("experiment-asset", args);
              a.download = args.file.split("/").at(-1);
              a.click();
            }"""

        # Normalise relative module specifiers before embedding as Blob modules.
        def local(match):
            target = posixpath.normpath(posixpath.join(posixpath.dirname(name), match[2]))
            return match[1] + "rs/" + target

        result["rs/" + name] = re.sub(
            r"""((?:from\s+|import\(\s*)["'])(\.\.?/[^"']+\.js)""", local, code
        )
    return result


def render(data):
    index = (DASHBOARD / "index.html").read_text()
    styles = "\n".join(
        path.read_text()
        for path in (
            DASHBOARD / "style.css",
            DASHBOARD / "workbench.css",
            HERE / "guide.css",
        )
    )
    index = replace(
        index,
        '<link rel="stylesheet" href="/style.css" />',
        "<style>" + styles + "</style>",
    )
    index = replace(
        index,
        '<script type="module" src="/app.js"></script>',
        """<meta http-equiv="Content-Security-Policy" content="default-src 'none'; script-src 'unsafe-inline' blob:; style-src 'unsafe-inline'; img-src blob: data:; connect-src 'none'; base-uri 'none'; form-action 'none'">
    <meta name="referrer" content="no-referrer">
    <meta name="description" content="RobotScope V3.1 · RK3576 板端实测，播放 ROS 2 通信记录，追踪视觉推理与图像排队耗时。">
    <link rel="icon" href="data:,">""",
    )
    index = replace(
        index, "RobotScope · 机器人运行观测与诊断", "RobotScope V3.1 · RK3576 实测回放"
    )
    index = replace(index, "本机观测服务", "公开归档 · 只读")
    index = replace(
        index,
        '<span class="tag" id="connection">连接中</span',
        '<span class="tag" id="connection">正在载入回放</span',
    )
    data = clean(data)
    public = encode(data)
    if PRIVATE.search(public):
        raise ValueError("归档仍含敏感字段")
    packed = gzip.compress(encode([data, modules()]).encode("utf-8"), compresslevel=7, mtime=0)
    raw = base64.b64encode(packed).decode("ascii")
    loader = (HERE / "load.js").read_text()
    if "</script" in loader:
        raise ValueError("无效的内联脚本")
    return replace(
        index,
        "</body>",
        f"""<noscript>请使用启用了 JavaScript 的现代浏览器查看历史回放。</noscript>
    <script type="application/octet-stream" id="replay-pack">{html.escape(raw)}</script>
    <script>{loader}</script>
  </body>""",
    )


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--db", type=Path, default=ROOT / "data/v3-acceptance-20261213/vision.sqlite")
    ap.add_argument("--out", type=Path, default=ROOT / "build-showcase/index.html")
    args = ap.parse_args()
    reviewed = review(args.db)
    with closing(
        sqlite3.connect(args.db.resolve().as_uri() + "?mode=ro&immutable=1", uri=True)
    ) as connection:
        connection.execute("BEGIN")
        data = telemetry(connection, reviewed)
    if review(args.db) != reviewed:
        raise ValueError("构建期间原库发生变化")
    data["assets"] = {}
    reports(data)
    output = render(data)
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(output)
    print(
        args.out,
        len(output.encode("utf8")),
        "bytes,",
        len(data["frames"]),
        "independent archived detections,",
        reviewed["frames"],
        "telemetry frames",
    )
