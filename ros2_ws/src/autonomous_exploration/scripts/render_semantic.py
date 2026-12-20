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


def review_slam(snapshot, latest=False, *, previous=()):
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
    if not original.startswith("completed-"):
        # 原地复核的来源可能是未完成的停车快照。完成时间以首次完成归档为准。
        original = snapshot.name
    marker = {"review_of": original}
    previous = [p.absolute() for p in previous]
    if previous:
        if any(p.parent != snapshot.parent or p.is_symlink() for p in previous):
            raise ValueError("前序快照必须位于同一任务归档根目录")
        marker["semantic_predecessors"] = [p.name for p in previous]
    # 时间戳用于归档排序。图上沿用采集任务的完成时间，导航文件与 manifest 保持一致。
    dest = snapshot.parent / f"completed-{time.time_ns()}-{os.getpid()}"
    with tempfile.TemporaryDirectory(dir=snapshot.parent, prefix=".semantic-review-") as tmp:
        stage = Path(tmp) / dest.name
        shutil.copytree(snapshot, stage)
        (stage / "review.json").write_text(json.dumps(marker) + "\n")
        if previous:
            export_report(stage, previous=previous)
        else:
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
    parser.add_argument("--previous", action="append", type=Path, default=[],
                        help="旧格式任务实际加载的前序快照，按时间先后重复传入，限 --review")
    args = parser.parse_args()
    if args.review:
        print(review_slam(args.snapshot.resolve(), args.latest, previous=args.previous))
    elif args.previous:
        parser.error("--previous 需要同时指定 --review")
    else:
        print(export_report(args.snapshot.resolve(), args.latest))
