"""Read exploration snapshots as finalized results, independently of telemetry wall time."""

import io
import json
import os
import stat
from pathlib import Path

from archive_io import Files, IDENT, MIB, checked_image, clean, finite, identity

SUMMARY = """snapshot_version state reason previous_state current_motion home_pose robot_pose target
returned_home home_error_m distance_m elapsed_sim_s dfs_distance_m backtrack_distance_m
frontier_distance_m visual_distance_m home_distance_m unclassified_distance_m plans planning_failures
frontier_visits backtracks nodes paths observable_free_coverage reachable_free_coverage
robot_center_coverage topological_processing_fraction map_clipped unknown_cells_in_map
last_scan_stamp semantic_start_ns semantic_cutoff_ns fixed_frame base_frame semantic_session_id
phase_history_complete visual_stations_completed visual_stations_skipped""".split()
SEMANTIC = """schema_version mission_id map_frame units navigation vision_status frames sensor_stamp_ns
performance confirmed_total confirmed_classes per_class models sampling_gaps_s errors""".split()
REPORTS = {
    "room": ("room-summary.png", "image/png"),
    "trajectory": ("trajectory-map.png", "image/png"),
    "objects": ("objects.json", "application/json"),
    "metrics": ("metrics.csv", "text/csv"),
    "track": ("trajectory_modes.csv", "text/csv"),
    "parameters": ("algorithm_parameters.yaml", "text/plain"),
}


def fields(d, keys):
    return {k: d[k] for k in keys if k in d}


def point(row):
    return isinstance(row, (list, tuple)) and len(row) >= 2 and all(finite(v) for v in row[:2])


def file_stamp(path):
    try:
        info = path.lstat()
    except FileNotFoundError:
        return None
    return info.st_mtime_ns if stat.S_ISREG(info.st_mode) else None


class Missions:
    def __init__(self, root):
        self.files = Files(root)

    def catalog(self):
        rows = []
        try:
            entries = os.scandir(self.files.root)
        except FileNotFoundError:
            return []
        with entries:
            for index, item in enumerate(entries):
                if index >= 8192:
                    raise ValueError("任务目录项超过 8192 项，请选择较小的任务根目录")
                if (
                    item.name.endswith(".partial")
                    or not IDENT.fullmatch(item.name)
                    or not item.is_dir(follow_symlinks=False)
                ):
                    continue
                directory = Path(item.path)
                modified = file_stamp(directory / "summary.yaml")
                if modified is None:
                    continue
                # 目录先提交，两张 PNG 随后原子发布。仅比较文件版本，避免反复读图。
                trajectory = file_stamp(directory / "trajectory-map.png")
                room = file_stamp(directory / "room-summary.png")
                rows.append(
                    dict(
                        id=item.name,
                        modified_ms=modified // 1000000,
                        revision=f"{modified}-{trajectory or 0}-{room or 0}",
                        fixture="fixture" in item.name.lower(),
                    )
                )
                if len(rows) > 1024:
                    raise ValueError("任务目录超过 1024 份，请选择较小的任务根目录")
        return sorted(rows, key=lambda r: (r["modified_ms"], r["id"]), reverse=True)

    def load(self, mid):
        mid = identity(mid)
        base = mid + "/"
        issues = []

        def optional(name, reader, fallback):
            try:
                return reader(base + name)
            except (FileNotFoundError, NotADirectoryError):
                return fallback
            except (ValueError, OSError, KeyError, TypeError, RecursionError) as exc:
                issues.append(name + " · " + str(exc)[:140])
                return fallback

        s = self.files.yaml(base + "summary.yaml")
        meta = optional("map.yaml", self.files.yaml, {})
        if not (
            meta.get("image") == "map.pgm"
            and meta.get("mode", "trinary") == "trinary"
            and finite(meta.get("resolution"))
            and meta["resolution"] > 0
            and isinstance(meta.get("origin"), list)
            and len(meta["origin"]) == 3
            and all(finite(n) for n in meta["origin"])
            and finite(meta.get("free_thresh"))
            and finite(meta.get("occupied_thresh"))
            and 0 <= meta["free_thresh"] < meta["occupied_thresh"] <= 1
            and meta.get("negate", 0) in (0, 1)
        ):
            meta = {}
            issues.append("缺少有效 trinary 栅格元数据")
        objects = optional("objects.json", self.files.json, {})
        if not isinstance(objects, dict):
            issues.append("objects.json 格式无效")
            objects = {}
        frame = s.get("fixed_frame")
        aligned = bool(
            frame
            and objects.get("map_frame") == frame
            and objects.get("units") == "metres"
            and objects.get("mission_id") == (s.get("semantic_session_id") or mid)
        )
        inventory = []
        for obj in (objects.get("objects") or [])[:2048]:
            if not isinstance(obj, dict):
                continue
            row = fields(
                obj,
                "id class confidence mean_confidence map_xy_m method uncertainty_m observations first_seen_ns last_seen_ns".split(),
            )
            view = obj.get("best_view") or {}
            if isinstance(view, dict):
                row["view"] = fields(view, ["stamp_ns", "confidence", "bbox_xyxy"])
                image = view.get("image") or ""
                if isinstance(row["view"].get("stamp_ns"), int):
                    row["view"]["stamp_ns"] = str(row["view"]["stamp_ns"])
                row["view"]["available"] = bool(
                    isinstance(image, str)
                    and image.startswith("objects/")
                    and IDENT.fullmatch(image[8:])
                    and image.lower().endswith(".jpg")
                )
            for k in ("first_seen_ns", "last_seen_ns"):
                if isinstance(row.get(k), int):
                    row[k] = str(row[k])
            inventory.append(row)
        topo = optional("topology.yaml", self.files.yaml, {})
        nodes = [
            fields(n, ["id", "parent", "pose", "created", "visited", "complete", "neighbors"])
            for n in (topo.get("nodes") or [])[:2048]
            if isinstance(n, dict) and point(n.get("pose"))
        ]
        edges = []
        budget = 24000
        for e in (topo.get("paths") or [])[:2048]:
            if not isinstance(e, dict):
                continue
            edge = fields(
                e, "id from to center goal length state failure traversed attempts".split()
            )
            pts = [p[:2] for p in e.get("trajectory") or [] if point(p)]
            edge["trajectory"] = pts[:budget]
            budget -= len(edge["trajectory"])
            edges.append(edge)
        trajectory = optional("trajectory_modes.csv", self.files.csv, None)
        if trajectory is None:
            trajectory = optional("trajectory.csv", self.files.csv, [])
        track = []
        for row in trajectory:
            if len(track) >= 40000:
                issues.append("轨迹显示前 40000 点")
                break
            try:
                xy = [float(row["x_m"]), float(row["y_m"])]
                if point(xy):
                    stamp = float(row["stamp_s"]) if row.get("stamp_s") else None
                    track.append(
                        [*xy, row.get("phase") or "UNKNOWN", stamp if finite(stamp) else None]
                    )
            except (ValueError, TypeError, KeyError):
                issues.append("轨迹行无效")
                break
        stamps = optional("trajectory_time.csv", self.files.csv, [])
        for i, row in enumerate(stamps):
            if i >= len(track):
                break
            try:
                if int(row["index"]) == i and row.get("scan_stamp_s"):
                    value = float(row["scan_stamp_s"])
                    track[i][3] = value if finite(value) else None
            except (KeyError, ValueError, TypeError):
                issues.append("轨迹时标与行号不符")
                break
        scan = optional("first-lidar-scan.json", self.files.json, {})
        scan = scan if isinstance(scan, dict) else {}
        raw_link = optional("robotscope-link.json", self.files.json, {})
        link = (
            fields(
                raw_link,
                [
                    "telemetry_session",
                    "device",
                    "instance",
                    "collection_session",
                    "mission_id",
                    "git",
                    "algorithm_version",
                    "model_version",
                    "environment",
                    "workload",
                ],
            )
            if isinstance(raw_link, dict)
            else {}
        )
        link["anchors"] = (
            [
                fields(a, ["scan_stamp_s", "received_ms"])
                for a in (raw_link.get("anchors") or [])[:8192]
                if isinstance(a, dict)
                and finite(a.get("scan_stamp_s"))
                and isinstance(a.get("received_ms"), int)
            ]
            if isinstance(raw_link, dict)
            else []
        )
        anchors = {}
        for anchor in link["anchors"]:
            source, received = anchor["scan_stamp_s"], anchor["received_ms"]
            if source in anchors and anchors[source] != received:
                anchors[source] = None
            else:
                anchors[source] = received
        if any(t is None for t in anchors.values()):
            issues.append("同一源时刻对应多个接收时间，已跳过这些锚点")
        link["anchors"] = [
            dict(scan_stamp_s=source, received_ms=t)
            for source, t in anchors.items()
            if t is not None
        ]
        if link.get("mission_id") != (s.get("semantic_session_id") or mid):
            link = {}
        files = []
        for key, (name, mime) in REPORTS.items():
            item = self.files.root / mid / name
            if item.is_file() and not item.is_symlink():
                files.append(dict(id=key, name=name, type=mime, bytes=item.stat().st_size))
        capture = optional("semantic-capture.json", self.files.json, {})
        return clean(
            dict(
                id=mid,
                mission_id=s.get("semantic_session_id") or mid,
                kind="final_snapshot",
                frame=frame,
                summary=fields(s, SUMMARY),
                map=meta,
                trajectory=track,
                route=[p[:2] for p in (s.get("planned_path_xy_m") or [])[:8192] if point(p)],
                topology=dict(nodes=nodes, edges=edges),
                frontiers=(s.get("frontiers") or [])[:2048],
                plans=(s.get("planning_events") or [])[-1024:],
                scan=dict(
                    frame=scan.get("frame"),
                    stamp_ns=scan.get("stamp_ns"),
                    xy=[p[:2] for p in (scan.get("xy") or [])[:8192] if point(p)],
                ),
                semantic=fields(objects, SEMANTIC),
                objects=inventory,
                aligned_objects=aligned,
                pending=len(objects["unlocalized_tracks"])
                if isinstance(objects.get("unlocalized_tracks"), list)
                else None,
                capture_segments=len(capture["segments"])
                if isinstance(capture, dict) and isinstance(capture.get("segments"), list)
                else None,
                link=link,
                files=files,
                issues=issues,
            )
        )

    def detections(self, mid, offset=0, limit=12):
        mid = identity(mid)
        offset, limit = int(offset), int(limit)
        if offset < 0 or not 1 <= limit <= 32:
            raise ValueError("逐帧记录分页范围无效")
        rows = []
        with self.files.stream(mid + "/detections.jsonl", 512 * MIB) as stream:
            end = os.fstat(stream.fileno()).st_size
            if offset > end:
                raise ValueError("逐帧位置超出文件")
            if offset:
                stream.seek(offset - 1)
                if stream.read(1) != b"\n":
                    raise ValueError("逐帧位置必须位于行首")
            for _ in range(limit):
                raw = stream.readline(128 * 1024 + 1)
                if not raw:
                    break
                if len(raw) > 128 * 1024:
                    raise ValueError("单帧记录超过读取限额")
                row = json.loads(raw)
                if not isinstance(row, dict) or not isinstance(row.get("detections"), list):
                    raise ValueError("逐帧检测记录格式无效")
                frame = fields(
                    row,
                    [
                        "segment",
                        "mission_id",
                        "map_frame",
                        "optical_frame",
                        "width",
                        "height",
                        "geometry",
                    ],
                )
                frame["stamp_ns"] = (
                    str(row["stamp_ns"]) if isinstance(row.get("stamp_ns"), int) else None
                )
                frame["box_count"] = len(row["detections"])
                frame["detections"] = [
                    fields(
                        d, ["class", "class_id", "confidence", "bbox_xyxy", "track_id", "object_id"]
                    )
                    for d in row["detections"][:128]
                    if isinstance(d, dict)
                ]
                rows.append(frame)
            next_offset = stream.tell() if stream.tell() < end else None
        return clean({"frames": rows, "next_offset": next_offset, "file": "detections.jsonl"})

    def asset(self, mid, kind, obj=None):
        from PIL import Image

        mid = identity(mid)
        base = mid + "/"
        if kind == "map":
            meta = self.files.yaml(base + "map.yaml")
            if meta.get("image") != "map.pgm" or meta.get("mode", "trinary") != "trinary":
                raise ValueError("地图编码不受支持")
            raw = checked_image(self.files.read(base + "map.pgm", 12 * MIB), "PPM")
            with Image.open(io.BytesIO(raw)) as image:
                if image.mode != "L":
                    raise ValueError("地图需要灰度 PGM")

                def palette(v):
                    p = v / 255 if meta.get("negate") else 1 - v / 255
                    return (
                        (39, 53, 65)
                        if p > meta["occupied_thresh"]
                        else (217, 225, 223)
                        if p < meta["free_thresh"]
                        else (78, 93, 101)
                    )

                data = image.convert("P")
                data.putpalette([c for i in range(256) for c in palette(i)])
                out = io.BytesIO()
                data.save(out, format="PNG")
            return "map.png", "image/png", out.getvalue()
        if kind == "photo":
            data = self.files.json(base + "objects.json")
            match = next((o for o in data["objects"] if o.get("id") == obj), None)
            image = (match or {}).get("best_view") or {}
            name = image.get("image") or ""
            if (
                not isinstance(name, str)
                or not name.startswith("objects/")
                or not name.endswith(".jpg")
            ):
                raise ValueError("物体没有归档图像")
            identity(name[8:])
            return (
                name[8:],
                "image/jpeg",
                checked_image(self.files.read(base + name, 4 * MIB), "JPEG"),
            )
        if kind not in REPORTS:
            raise ValueError("未知报告")
        name, mime = REPORTS[kind]
        raw = self.files.read(base + name, 12 * MIB)
        if mime == "image/png":
            checked_image(raw, "PNG")
        return name, mime, raw
