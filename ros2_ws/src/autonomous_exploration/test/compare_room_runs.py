#!/usr/bin/env python3
"""比较 room_replay 相同世界坐标实验，输出轨迹和带独立真值分母的 CSV。"""
import argparse
import csv
from pathlib import Path

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
from matplotlib.collections import LineCollection
from matplotlib.colors import ListedColormap
from matplotlib.lines import Line2D
import numpy as np
import yaml

from evaluate_map import Raster, evaluate

COLORS = {"UNKNOWN": "#437eae", "DFS": "#086baf", "BACKTRACK": "#d77619",
          "FRONTIER": "#9b4fa8", "HOME": "#14856f"}


# 读取任务自报统计和独立地图评价，用同一参考系比较两趟路线与覆盖情况。
def read_case(directory, lidar, floor):
    summary = yaml.safe_load((directory / "summary.yaml").read_text())
    independent = yaml.safe_load((directory / "truth_metrics.yaml").read_text())
    estimate = Raster(directory / "map.yaml")
    with (directory / "truth.csv").open() as stream:
        first = next(csv.DictReader(stream))
        spawn = float(first["x_m"]), float(first["y_m"])
    params = yaml.safe_load((directory / "algorithm_parameters.yaml").read_text())
    metrics, _ = evaluate(lidar, floor, estimate, spawn, (0., 0., 0.), summary["rotation_radius_m"],
                          params["lidar_max_range"], directory / "truth.csv")
    track = directory / "trajectory_modes.csv"
    if not track.exists():
        track = directory / "trajectory.csv"
    with track.open() as stream:
        points = list(csv.DictReader(stream))
    xy = np.array([(float(p["x_m"]), float(p["y_m"])) for p in points])
    return summary, independent, metrics, estimate, xy, [p.get("phase", "UNKNOWN") for p in points]


# 将参考场景、估计地图和分阶段轨迹放到相同的世界坐标范围内绘制。
def panel(ax, case, version, scene, bounds):
    s, _, _, grid, xy, phases = case
    x, y, _ = grid.origin
    h, w = grid.cells.shape
    image = np.where(grid.cells == -1, 0, np.where(grid.cells == 0, 1, 2))
    ax.imshow(image, origin="lower", interpolation="nearest",
              extent=(x, x + w * grid.resolution, y, y + h * grid.resolution),
              cmap=ListedColormap(["#c6cbd0", "#fcfbf7", "#222830"]), vmin=0, vmax=2)
    segments = np.stack((xy[:-1], xy[1:]), axis=1)
    ax.add_collection(LineCollection(segments, colors=[COLORS[p] for p in phases[1:]], linewidths=1.1))
    ax.plot(*xy[0], "o", mfc="none", mec="#171a1e", ms=9, mew=1.3)
    ax.plot(s["robot_pose"]["x"], s["robot_pose"]["y"], "x", color="#b52e37", ms=7, mew=1.7)
    ax.set(xlim=bounds[:2], ylim=bounds[2:], aspect="equal", xlabel="x (m)", ylabel="y (m)")
    title = scene.removeprefix("fortress_").replace("_", " ").capitalize()
    ax.set_title(f"{title} start  /  {version}\n{s['state']}    {s['distance_m']:.1f} m", fontsize=11)


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--before", required=True, type=Path)
    ap.add_argument("--after", required=True, type=Path)
    ap.add_argument("--reference", required=True, type=Path)
    ap.add_argument("--scene", action="append", required=True)
    ap.add_argument("--output", required=True, type=Path)
    args = ap.parse_args()
    lidar = Raster(args.reference / "lidar_truth.yaml")
    floor = Raster(args.reference / "body_truth.yaml")
    h, w = floor.cells.shape
    x, y, _ = floor.origin
    bounds = [x, x+w*floor.resolution, y, y+h*floor.resolution]
    fig, axes = plt.subplots(len(args.scene), 2, figsize=(9, 4.7 * len(args.scene)), squeeze=False)
    rows = []
    for i, scene in enumerate(args.scene):
        for j, (version, root) in enumerate([("Baseline", args.before), ("Revised", args.after)]):
            case = read_case(root / scene, lidar, floor)
            s, truth, cov, *_ = case
            panel(axes[i, j], case, version, scene, bounds)
            row = dict(scene=scene, version=version)
            for k in ("state", "reason", "returned_home", "elapsed_sim_s", "distance_m", "dfs_distance_m",
                      "backtrack_distance_m", "frontier_distance_m", "home_distance_m", "repeated_failed_travel_m",
                      "nodes", "node_matches", "entrances", "paths", "connected_edges", "completed_paths", "observed_paths",
                      "unreachable_paths", "topological_processing_fraction", "plans", "planning_failures",
                      "failed_goals", "backtracks", "frontier_visits", "reachable_frontiers_at_last_check",
                      "home_error_m", "process_cpu_percent_since_start", "process_peak_rss_kib"):
                row[k] = s.get(k)
            row.update(truth)
            for k in ("correctly_mapped_reachable_cells", "reachable_free_cells", "reachable_free_coverage",
                      "observable_free_cells", "observed_free_cells", "coverage", "robot_center_coverage",
                      "reachable_unobserved_cells", "reachable_marked_occupied_cells",
                      "observable_unknown_cells", "observable_marked_occupied_cells",
                      "false_free_on_reference_obstacles", "unobservable_reference_free_cells"):
                row[k] = cov[k]
            rows.append(row)
    handles = [Line2D([], [], color=color, label="Baseline track" if key == "UNKNOWN" else key)
               for key, color in COLORS.items()]
    handles += [Line2D([], [], marker="o", mfc="none", color="#171a1e", ls="none", label="Start"),
                Line2D([], [], marker="x", color="#b52e37", ls="none", label="Finish")]
    fig.legend(handles=handles, loc="lower center", ncol=4, frameon=False)
    fig.tight_layout(rect=(0, .08, 1, 1))
    args.output.mkdir(parents=True, exist_ok=True)
    fig.savefig(args.output / "room-trajectories.png", dpi=150)
    plt.close(fig)
    with (args.output / "room-comparison.csv").open("w", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=rows[0], lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)


if __name__ == "__main__":
    main()
