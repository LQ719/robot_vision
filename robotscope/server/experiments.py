"""Published project results. Only registered relative artifacts are accessible to HTTP."""

import csv
import io
import json
from pathlib import Path

from archive_io import Files, MIB, checked_image, clean

SOURCES = {
    "training": (
        "模型训练与评估",
        "validation/public-train/train",
        "results.csv test_metrics.json args.yaml results.png BoxPR_curve.png confusion_matrix.png confusion_matrix_normalized.png val_batch0_pred.jpg",
    ),
    "patrol": (
        "导航与巡检",
        "validation/patrol/mission",
        "survey-summary.json landmarks-odom.csv report.md semantic-odom.png live-examples.jpg",
    ),
    "bench": (
        "板端性能与采集开销",
        "validation/robotscope",
        "benchmark-rk3576.json collection-rk3576.json dashboard-v2/verification.json dashboard-v2.1/verification.json",
    ),
    "algorithm": (
        "探索与定位评价",
        "ros2_ws/src/autonomous_exploration/docs/validation",
        "room-comparison.csv scene-comparison.csv braking-comparison.csv parameter-comparison.csv room-accuracy.json room-semantics.json room-accuracy.png room-trajectories.png room-semantics.png",
    ),
    "vision-loop": (
        "视觉链路实验",
        "validation",
        "npu-stream/summary.json cpu-loop/summary.json gui-loop/summary.json loop/summary.json pc-recording/summary.json public_npu_metrics.json meeting_npu.json meeting_npu.jpg",
    ),
}
MIME = {
    ".png": "image/png",
    ".jpg": "image/jpeg",
    ".csv": "text/csv",
    ".md": "text/plain",
    ".yaml": "text/plain",
    ".json": "application/json",
}


class Experiments:
    def __init__(self, project):
        self.files = Files(project)

    def catalog(self):
        result = []
        for key, (label, folder, names) in SOURCES.items():
            entries = []
            for name in names.split():
                path = self.files.root / folder / name
                if path.is_file() and not path.is_symlink():
                    s = path.stat()
                    entries.append(
                        dict(
                            name=name,
                            source=folder + "/" + name,
                            bytes=s.st_size,
                            modified_ms=s.st_mtime_ns // 1000000,
                        )
                    )
            result.append(dict(id=key, label=label, files=entries))
        return result

    def asset(self, key, name):
        if key not in SOURCES or name not in SOURCES[key][2].split():
            raise ValueError("未登记此实验产物")
        ext = Path(name).suffix
        raw = self.files.read(SOURCES[key][1] + "/" + name, 12 * MIB)
        if ext in (".png", ".jpg"):
            checked_image(raw, "PNG" if ext == ".png" else "JPEG")
        return Path(name).name, MIME[ext], raw

    def data(self, key, name):
        _, mime, raw = self.asset(key, name)
        if mime == "application/json":
            return clean(json.loads(raw))
        if mime == "text/csv":
            rows = list(csv.DictReader(io.StringIO(raw.decode("utf-8-sig"))))
            if len(rows) > 12000:
                raise ValueError("表格超过网页读取限制，可下载原件")
            return [{str(k).strip(): str(v).strip() for k, v in row.items()} for row in rows]
        raise ValueError("请选择 CSV 或 JSON 分析数据")
