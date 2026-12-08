import json
import os
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DEFAULT_CONFIG = ROOT / "config/vision.json"


def read_json(path):
    return json.loads(Path(path).read_text(encoding="utf-8"))


# 先在同目录写完整临时 JSON，再替换目标，读者能看到一份完整快照。
def atomic_json(path, data):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile("w", dir=path.parent, delete=False, encoding="utf-8") as f:
        try:
            json.dump(data, f, ensure_ascii=False, indent=2, allow_nan=False)
            f.write("\n")
            f.flush()
            os.fsync(f.fileno())
            f.close()
            os.replace(f.name, path)
        finally:
            Path(f.name).unlink(missing_ok=True)


# 相对路径以配置文件所在目录为基准解析，并在启动前核对检测门限和空间话题是否兼容。
def config(path=DEFAULT_CONFIG):
    path = Path(path).resolve()
    cfg = read_json(path)
    for key in ("manifest", "session_root"):
        cfg[key] = (path.parent / cfg[key]).resolve()
    if not 0 < cfg["max_fps"] <= 120 or cfg["max_age_s"] <= 0:
        raise ValueError("max_fps / max_age_s 无效")
    for key in ("track_iou", "confidence", "nms_iou"):
        if not 0 < cfg[key] <= 1:
            raise ValueError(f"{key} 必须在 (0,1] 内")
    if cfg["max_detections"] < 1 or cfg["track_gap_s"] <= 0 or cfg["snapshot_interval_s"] <= 0:
        raise ValueError("检测数量、轨迹寿命和保存周期必须为正")
    cfg.setdefault("scene_topic", cfg["results_topic"].rsplit("/", 1)[0] + "/scene")
    outputs = [cfg[k] for k in ("results_topic", "preview_topic", "scene_topic", "relay_topic")]
    if len(set(outputs)) != len(outputs) or cfg["camera_topic"] in outputs[:3]:
        raise ValueError("图像输入、预览和检测结果的话题冲突")
    spatial = cfg["spatial"]
    if (
        any(
            spatial[k]
            for k in (
                "base_frame",
                "registered_rectified_depth_topic",
                "camera_info_topic",
                "occupancy_topic",
            )
        )
        and not spatial["map_frame"]
    ):
        raise ValueError("请指定已核实的目标地图坐标系")
    if (
        not 0 < spatial["near_m"] < spatial["far_m"]
        or spatial["association_m"] <= 0
        or spatial["sync_tolerance_ms"] < 0
    ):
        raise ValueError("深度范围、关联半径或同步容差无效")
    return cfg
