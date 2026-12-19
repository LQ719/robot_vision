#!/usr/bin/env python3
"""Rebuild the semantic map from this mission's measured detections and navigation snapshot."""

import argparse
import json
import os
import re
import shutil
import tempfile
import time
from pathlib import Path

from render_trajectory import publish_latest
from slam_snapshot import verify
from vision.semantic_report import export_report, load_yaml


def review_slam(snapshot, latest=False):
    """Reprocess a completed SLAM capture in a distinct, verifiable RobotScope archive."""
    if (not re.fullmatch(r"completed-[0-9]{19}-[0-9]+", snapshot.name)
            or load_yaml(snapshot / "summary.yaml").get("state") != "COMPLETED"):
        raise ValueError("复核只接受已完成的 SLAM 快照")
    for name in ("detections.jsonl", "semantic-capture.json", "trajectory-map.png"):
        if not (snapshot / name).is_file():
            raise ValueError(f"缺少原始归档文件 {name}")
    if any(p.is_symlink() for p in snapshot.rglob("*")):
        raise ValueError("复核目录中包含链接，拒绝复制")
    verify(snapshot)
    prior = snapshot / "review.json"
    original = json.loads(prior.read_text())["review_of"] if prior.exists() else snapshot.name
    # 时间戳用于归档排序。图上沿用采集任务的完成时间，导航文件与 manifest 保持一致。
    dest = snapshot.parent / f"completed-{time.time_ns()}-{os.getpid()}"
    with tempfile.TemporaryDirectory(dir=snapshot.parent, prefix=".semantic-review-") as tmp:
        stage = Path(tmp) / dest.name
        shutil.copytree(snapshot, stage)
        (stage / "review.json").write_text(json.dumps({"review_of": original}) + "\n")
        export_report(stage)
        verify(stage)
        if dest.exists():
            raise FileExistsError(dest)
        stage.rename(dest)
        if latest:
            publish_latest(dest / "trajectory-map.png", "latest-trajectory.png", tmp)
            publish_latest(dest / "room-summary.png", "latest-room-summary.png", tmp)
    return dest / "room-summary.png"


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("snapshot", type=Path)
    parser.add_argument("--latest", action="store_true")
    parser.add_argument("--review", action="store_true", help="从完整 SLAM 快照生成独立复核归档，保留原件")
    args = parser.parse_args()
    render = review_slam if args.review else export_report
    print(render(args.snapshot.resolve(), args.latest))
