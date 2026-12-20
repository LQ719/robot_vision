"""Verified camera journals for resumed SLAM explorations."""

import json
import re
from collections import Counter
from dataclasses import dataclass

import yaml


def load_yaml(path):
    with path.open(encoding="utf-8") as f:
        return yaml.load(f, Loader=getattr(yaml, "CSafeLoader", yaml.SafeLoader))


# 视觉进程可能在一趟任务中重启。按时间窗合并分段文件并去掉相同曝光戳。
def load_frames(files, start, end):
    frames, errors = {}, Counter()
    for path in files:
        with path.open() as f:
            for line in f:
                try:
                    row = json.loads(line)
                except json.JSONDecodeError:
                    errors["incomplete_json_line"] += 1
                    continue
                if not start <= row["stamp_ns"] <= end:
                    continue
                if "error" in row:
                    errors[row["error"]] += 1
                else:
                    # 订阅者重启后可能再次收到同一曝光帧，按时间戳消重。
                    frames.setdefault(row["stamp_ns"], row)
    return sorted(frames.values(), key=lambda r: r["stamp_ns"]), errors


def session_window(summary):
    return dict(id=summary["semantic_session_id"], start_ns=summary["semantic_start_ns"],
                cutoff_ns=summary["semantic_cutoff_ns"], recovered=bool(summary.get("semantic_recovered_segment")))


@dataclass
class Capture:
    sessions: list
    segments: list
    frames: list
    errors: Counter
    scan: dict | None

    def validate(self, summary):
        if not self.sessions or self.sessions[-1] != session_window(summary):
            raise ValueError("视觉归档末段与快照不符")
        windows = {}
        last = -1
        for s in self.sessions:
            if (not re.fullmatch(r"[0-9]+-[0-9]+", s["id"]) or s["id"] in windows
                    or not last < s["start_ns"] <= s["cutoff_ns"]
                    or (windows and not s["recovered"])):
                raise ValueError("恢复顺序、会话编号或采集时间窗有冲突")
            windows[s["id"]] = s
            last = s["cutoff_ns"]
        owners = {}
        for seg in self.segments:
            if (seg["id"] not in windows or seg["frame"] != summary["fixed_frame"]
                    or seg["segment"] in owners):
                raise ValueError("视觉日志与探索任务或坐标系不符")
            owners[seg["segment"]] = seg["id"]
        for f in self.frames:
            sid = f.setdefault("mission_id", summary["semantic_session_id"])
            if (sid not in windows or owners.get(f["segment"]) != sid
                    or f.setdefault("map_frame", summary["fixed_frame"]) != summary["fixed_frame"]
                    or not windows[sid]["start_ns"] <= f["stamp_ns"] <= windows[sid]["cutoff_ns"]):
                raise ValueError("逐帧记录属于其他任务、时间窗或地图坐标系")
        return self


def verified_capture(root, name, *, child=None):
    """Read one explicitly loaded predecessor. Never infer lineage from directory order."""
    from slam_snapshot import verify

    path = root / name
    if (not re.fullmatch(r"(?:manual|failure|completed)-[0-9]{19}-[0-9]+", name)
            or path.is_symlink() or not path.is_dir() or any(p.is_symlink() for p in path.iterdir())):
        raise ValueError("恢复来源必须是同目录的独立快照")
    verify(path)
    if child is not None:
        # 闭环会改变旧轨迹的坐标，曝光时序和图节点编号的历史前缀保持不变。
        for key in ("trajectory_time.csv", "anchor_epochs.csv"):
            prefix = (path / key).read_bytes()
            if prefix.count(b"\n") < 2 or not (child / key).read_bytes().startswith(prefix):
                raise ValueError(f"恢复快照 {name} 的 {key} 不是后续记录的前缀")
    summary = load_yaml(path / "summary.yaml")
    saved = json.loads((path / "semantic-capture.json").read_text())
    sessions = saved.get("sessions", [session_window(summary)])
    frames, errors = load_frames([path / "detections.jsonl"], sessions[0]["start_ns"],
                                 summary["semantic_cutoff_ns"])
    if errors or not frames:
        raise ValueError("恢复来源缺少完整的逐帧记录")
    scan = path / "first-lidar-scan.json"
    return Capture(sessions, saved["segments"], frames, Counter(saved.get("errors", {})),
                   json.loads(scan.read_text()) if scan.is_file() else None).validate(summary)


def prior_table_views(root, event):
    """Retain calibrated table observations for the existing table survey planner."""
    if event["frame"] != "map" or not event.get("parent_snapshot"):
        return []
    capture = verified_capture(root, event["parent_snapshot"])
    if (capture.sessions[-1]["cutoff_ns"] >= event["start_ns"]
            or any(s["id"] == event["id"] for s in capture.sessions)):
        raise ValueError("桌面补拍来源和当前时段有冲突")
    views = []
    for frame in capture.frames:
        if frame.get("origin") is None or not frame.get("slam_anchors"):
            continue
        tables = [d for d in frame["detections"] if d["class"] in ("table", "dining table")]
        if tables:
            views.append(dict(frame, detections=tables))
    return views


def combine(snapshot, summary, current, previous):
    """Rebuild a single timeline before reprojection, tracking, ID assignment and counting."""
    if summary.get("map_source") != "slam_toolbox" or not summary.get("semantic_recovered_segment"):
        raise ValueError("只有恢复的 SLAM 任务可以合并历史观测")
    child = snapshot
    sources = {}
    captures = [current]
    for path in reversed(previous):
        parent = verified_capture(path.parent, path.name, child=child)
        captures.insert(0, parent)
        sources.update({s["segment"]: path for s in parent.segments})
        child = path
    joined = Capture([s for c in captures for s in c.sessions],
                     [s for c in captures for s in c.segments],
                     [f for c in captures for f in c.frames],
                     sum((c.errors for c in captures), Counter()), captures[0].scan)
    return joined.validate(summary), sources
