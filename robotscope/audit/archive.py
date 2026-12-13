"""Reconcile the released bytes against independent inputs, including separate mission and reports."""

import base64
import gzip
import math
from collections import Counter, defaultdict

import yaml
from base import DB, ROOT, TMP, Path, compare, csv, digest, json, pct, read, save, table
from service import raw


def packed(path):
    pack = path.read_text().split('id="replay-pack">')[1].split("<")[0]
    return json.loads(gzip.decompress(base64.b64decode(pack)))[0]


def leaves(obj, p=""):
    if isinstance(obj, dict):
        for k, v in obj.items():
            yield from leaves(v, p + "/" + k)
    elif isinstance(obj, list):
        for i, v in enumerate(obj):
            yield from leaves(v, p + "/" + str(i))
    else:
        yield p, obj


def check(a, b):
    x = dict(leaves(a))
    y = dict(leaves(b))
    changed = [j for j, k in x.items() if j not in y or y[j] != k]
    return [
        len(x),
        len(y),
        len(changed),
        sum(type(x[j]) in (int, float) for j in changed),
        len(y.keys() - x.keys()),
    ]


def trajectory(p):
    summary = yaml.load(
        (p / "summary.yaml").read_text(),
        Loader=getattr(yaml, "CSafeLoader", yaml.SafeLoader),
    )
    homes = [summary[k] for k in ("home_pose", "robot_pose")]
    home = math.dist(*[[v["x"], v["y"]] for v in homes])
    path = list(csv.DictReader((p / "trajectory_modes.csv").open()))
    xy = [(float(r["x_m"]), float(r["y_m"])) for r in path]
    return [
        len(xy),
        summary.get("distance_m"),
        sum(math.dist(u, v) for u, v in zip(xy, xy[1:])),
        sum(v for k, v in summary.items() if k.endswith("_distance_m")),
        summary["home_error_m"],
        home,
    ]


def interpolation(x, q):
    a = sorted(x)
    i = q * (len(a) - 1)
    return round(a[int(i)] + (i - int(i)) * (a[math.ceil(i)] - a[int(i)]), 2)


def main():
    f = TMP / "new.html"
    d = packed(f)
    checks = []
    result = {
        "sha256": digest(f),
        "git_pages_same": digest(f) == digest(TMP / "branch.html"),
    }
    for r, s in zip(d["samples"], raw(DB / "vision.sqlite"), strict=True):
        assert (r["id"], r["seq"], r["received_ms"]) == (
            s["id"],
            s["seq"],
            s["received_ms"],
        )
        # ROS free text and identifiers intentionally withheld.
        s["data"].get("ros", {}).pop("events", None)
        checks.append(["sample", r["seq"], *check(r, s)])
    with read(DB / "vision.sqlite") as c:
        spans = {
            x["span_id"]: x
            for (x,) in [
                (json.loads(r[0]),) for r in c.execute("select payload from spans")
            ]
        }
        events = {
            tuple(r)
            for r in c.execute("select id,ordinal,type,level,at_ms from events")
        }
    public = {
        x["span_id"]: {
            k: v for k, v in x.items() if k not in ["finish_ms", "offset_ms"]
        }
        for t in d["profile"]["chains"].values()
        for x in t["spans"]
    }
    gaps = []
    for x in public.values():
        if "publish_to_receive_ms" in x["attributes"]:
            (pub,) = [
                v
                for v in spans.values()
                if v["parent_span_id"] == x["parent_span_id"]
                and v["stage"] == "publish"
            ]
            assert pub["stage"] == "publish" and x["trace_id"] == pub["trace_id"]
            gap = (x["start_ns"] - pub["start_ns"]) / 1e6
            gaps.append(
                [x["sequence"], gap, x["attributes"].pop("publish_to_receive_ms")]
            )
    result["derived_receipt"] = [len(gaps), sum(compare(a, b) for _, a, b in gaps)]
    table("receipt", "接收序号 独算ms 附加字段ms", gaps)
    checks.append(["spans", len(public), *check(public, spans)])
    result.update(
        events=len(events),
        events_match=events
        == {
            tuple(r[k] for k in ["id", "ordinal", "type", "level", "at_ms"])
            for r in d["events"]
        },
        ranges=len(d["ranges"]),
        latest_sample_seq=d["samples"][-1]["seq"],
        time_edges=[
            d["timeline"].get("first"),
            d["samples"][0]["received_ms"],
            d["samples"][-1]["received_ms"],
            d["timeline"].get("last"),
        ],
        scopes=len(
            set((s["session"], s["instance"], s["device"]) for s in d["samples"])
        ),
        hidden_key_count=sum(
            k.split("/")[-1]
            in {
                "cmdline",
                "command_lines",
                "boot_id",
                "ips",
                "password",
                "mac",
                "secret",
                "token",
            }
            for k, _ in leaves(d)
        ),
    )
    for name, g in d["runs"].items():
        o = json.loads((ROOT / "docs/evidence/lab" / Path(name).name).read_text())
        checks.append(["lab", g["kind"], *check(g, o)])
    dirs = {
        "bench": "validation/robotscope",
        "training": "validation/public-train/train",
        "algorithm": "ros2_ws/src/autonomous_exploration/docs/validation",
        "patrol": "validation/patrol/mission",
    }
    for name, t in d["tables"].items():
        cat, f = name.split("/", 1)
        path = ROOT.parent / dirs[cat] / f
        orig = (
            json.loads(path.read_text())
            if name.endswith(".json")
            else [
                {k.strip(): v.strip() for k, v in r.items()}
                for r in csv.DictReader(path.open(encoding="utf-8-sig"))
            ]
        )
        checks.append(["report", name, *check(t, orig)])
    m = d["mission"]
    p = ROOT.parent / "ros2_ws/exploration_runs" / m["id"]
    frames = [json.loads(r) for r in (p / "detections.jsonl").open()]
    obj = json.loads((p / "objects.json").read_text())
    checks.append(
        [
            "mission",
            "summary",
            *check(
                m["summary"],
                yaml.load(
                    (p / "summary.yaml").read_text(),
                    Loader=getattr(yaml, "CSafeLoader", yaml.SafeLoader),
                ),
            ),
        ]
    )
    checks.append(["mission", "semantic", *check(m["semantic"], obj)])
    counts = Counter()
    stamps = []
    bad = Counter()
    perf = defaultdict(list)
    walls = defaultdict(list)
    for r, s in zip(d["frames"], frames, strict=True):
        stamps.append(int(r["stamp_ns"]))
        for k, v in r.items():
            if k == "detections":
                if len(v) != len(s[k]):
                    bad["truncated"] += 1
                for u, w in zip(v, s[k]):
                    if any(w.get(j) != a for j, a in u.items()):
                        bad["box"] += 1
                    counts[u["class"]] += 1
                    if not 0 <= u["confidence"] <= 1:
                        bad["confidence"] += 1
                    x, y, a, b = u["bbox_xyxy"]
                    if not 0 <= x <= a <= s["width"] or not 0 <= y <= b <= s["height"]:
                        bad["extent"] += 1
            elif k == "box_count":
                if v != len(s["detections"]):
                    bad[k] += 1
            elif str(v) != str(s.get(k)):
                bad[k] += 1
        if s["mission_id"] != m["mission_id"] or s["map_frame"] != m["frame"]:
            bad["link"] += 1
        for k, x in s["metrics"].items():
            if x is not None:
                perf[k].append(x)
        walls[s["segment"]].append(s["metrics"]["wall_s"])
    ref = m["semantic"]["performance"]
    measure = []
    for k, y in ref.items():
        x = perf[k]
        if isinstance(y, dict):
            for field, q in [("median", 0.5), ("p95", 0.95), ("max", 1)]:
                measure.append(
                    [k, field, len(x), y[field], interpolation(x, q), pct(x, q * 100)]
                )
    fps = sum(len(x) - 1 for x in walls.values()) / sum(
        max(x) - min(x) for x in walls.values()
    )
    measure.append(
        [
            "processed_wall_fps",
            "mean",
            len(stamps),
            ref["processed_wall_fps"],
            round(fps, 2),
            None,
        ]
    )
    table("semantic", "字段 统计 n 归档 独立重算 最近秩参考", measure)
    confirmed = Counter(o["class"] for o in obj["objects"])
    result["mission"] = dict(
        task=m["id"],
        link=m["link"],
        kind=m["kind"],
        fixture=d["missions"][0]["fixture"],
        frames=len(frames),
        distinct=len(set(stamps)),
        ordered=stamps == sorted(stamps),
        detections=counts,
        total_boxes=sum(counts.values()),
        objects=confirmed,
        classes_match=all(
            v == {"confirmed": confirmed[k], "detections_2d": counts[k]}
            for k, v in m["semantic"]["per_class"].items()
        ),
        issues=bad,
        missing_assets=[r["id"] for r in m["files"] if r["id"] not in d["assets"]],
        topology=[len(m["topology"][k]) for k in ["nodes", "edges"]],
        motion=trajectory(p),
        time_sim_s=m["summary"]["elapsed_sim_s"],
    )
    other = []
    for i, folder in enumerate(sorted(p.parent.glob("*/summary.yaml"))):
        try:
            other.append(
                [i + 1, folder.parent == p, *trajectory(folder.parent), "有轨迹"]
            )
        except (KeyError, FileNotFoundError, TypeError, ValueError) as err:
            other.append([i + 1, folder.parent == p, *[None] * 6, type(err).__name__])
    table(
        "missions",
        "编号 当前公开 坐标数 报告距离m 轨迹折线m 分段之和m 返航误差m 独算位姿差m 证据",
        other,
    )
    table(
        "archive",
        "来源 编号或名称 公开叶字段 源叶字段 不等或源缺失 其中数值 仅原始存在",
        checks,
    )
    save("archive.json", result)


if __name__ == "__main__":
    main()
