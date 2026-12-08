#!/usr/bin/env python3
"""Rebuild the semantic map from this mission's measured detections and navigation snapshot."""

import argparse
from pathlib import Path

from vision.semantic_report import export_report


# 这个离线入口从已保存的快照重建房间总结图，读取的是该任务的检测记录。
if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("snapshot", type=Path)
    parser.add_argument("--latest", action="store_true")
    args = parser.parse_args()
    print(export_report(args.snapshot.resolve(), args.latest))
