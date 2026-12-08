import argparse
import hashlib
import json
import math
import os
import random
import shutil
import tempfile
from collections import Counter
from pathlib import Path

import cv2
import numpy as np
import yaml

from vision.settings import atomic_json, read_json


# 类名列表的顺序就是模型类别索引，标注、训练与推理必须共同遵守。
def classes(path):
    names = read_json(path)
    if (
        not isinstance(names, list)
        or not names
        or not all(isinstance(n, str) and n.strip() for n in names)
        or len(set(names)) != len(names)
    ):
        raise ValueError("类别文件需要唯一、有序的名称数组")
    return names


# 一个 YOLO 框由类别和归一化中心、宽高组成，空标签文件用于明确确认过的负样本。
def label_rows(path, count):
    if not path.is_file():
        raise ValueError(f"缺少标注 {path}。确认的负样本应提供空 txt")
    rows = []
    for no, line in enumerate(path.read_text().splitlines(), 1):
        if not line.strip():
            continue
        parts = line.split()
        try:
            cid = int(parts[0])
            x, y, w, h = map(float, parts[1:])
            if (
                not 0 <= cid < count
                or not all(map(math.isfinite, (x, y, w, h)))
                or min(w, h) <= 0
                or min(x - w / 2, y - h / 2) < -1e-6
                or max(x + w / 2, y + h / 2) > 1 + 1e-6
            ):
                raise ValueError()
        except (ValueError, IndexError):
            raise ValueError(f"YOLO 标注无效 {path}:{no}") from None
        rows.append((cid, x, y, w, h))
    return rows


def images(directory):
    return sorted(
        p
        for p in directory.iterdir()
        if p.is_file() and p.suffix.lower() in (".jpg", ".jpeg", ".png")
    )


# 以每个实例在掩膜中的可见像素取包围框，忽略规则由实例 ID 到类名的映射给出。
def mask_labels(mask, mapping, names, min_pixels=1):
    if mask.ndim != 2 or mask.dtype.kind not in "ui":
        raise ValueError("实例掩膜必须是单通道整数 ID")
    height, width = mask.shape
    lines = []
    for instance in np.unique(mask):
        key = str(instance)
        if key not in mapping:
            raise ValueError(f"实例 {key} 缺少类别映射，可显式设为 null 以忽略")
        name = mapping[key]
        if name is None:
            continue
        cid = names.index(name)
        yy, xx = np.where(mask == instance)
        if len(yy) < min_pixels:
            continue
        x1, y1, x2, y2 = xx.min(), yy.min(), xx.max() + 1, yy.max() + 1
        lines.append(
            f"{cid} {(x1 + x2) / (2 * width):.8f} {(y1 + y2) / (2 * height):.8f} "
            f"{(x2 - x1) / width:.8f} {(y2 - y1) / height:.8f}"
        )
    return "\n".join(lines) + ("\n" if lines else "")


# 新生成的标签与已有标注比较，避免重新生成时覆盖人工修订。
def from_masks(group, names, mapping_path, min_pixels):
    labels = group / "labels"
    labels.mkdir(exist_ok=True)
    for image in images(group / "images"):
        out = labels / (image.stem + ".txt")
        mask = cv2.imread(str(group / "masks" / (image.stem + ".png")), cv2.IMREAD_UNCHANGED)
        rgb = cv2.imread(str(image))
        if mask is None or rgb is None or mask.shape[:2] != rgb.shape[:2]:
            raise ValueError(f"图像与配对实例图尺寸不符 {image}")
        mapping = read_json(mapping_path or group / "masks" / (image.stem + ".json"))
        content = mask_labels(mask, mapping, names, min_pixels)
        with tempfile.NamedTemporaryFile("w", dir=labels, delete=False, encoding="utf-8") as f:
            try:
                f.write(content)
                f.close()
                try:
                    os.link(f.name, out)
                except FileExistsError:
                    if out.read_text(encoding="utf-8") != content:
                        raise ValueError(f"已有不同标注 {out}，请保留人工修改并核对") from None
            finally:
                Path(f.name).unlink(missing_ok=True)


# 以采集组为拆分单位，同段连续帧留在同一集合，降低训练和测试互相泄漏的风险。
def split_groups(groups, seed):
    if len(groups) < 3:
        raise ValueError("至少需要三个独立采集组，分别划入 train、val、test")
    order = list(sorted(groups))
    random.Random(seed).shuffle(order)
    nval = max(1, int(len(order) * 0.15))
    ntest = max(1, int(len(order) * 0.15))
    return {
        "test": order[:ntest],
        "val": order[ntest : ntest + nval],
        "train": order[ntest + nval :],
    }


# 按分组计划生成可复现的数据目录，再检查图片摘要是否跨集合重复。
def prepare(source, out, names, seed, assignment=None):
    groups = {p.name: p for p in source.iterdir() if (p / "images").is_dir()}
    plan = read_json(assignment) if assignment else split_groups(groups, seed)
    if set(plan) != {"train", "val", "test"} or not all(
        isinstance(x, list) and x for x in plan.values()
    ):
        raise ValueError("三个集合均需分配完整采集组")
    assigned = [g for split in plan.values() for g in split]
    if len(set(assigned)) != len(assigned) or set(assigned) != set(groups):
        raise ValueError("组有遗漏、重复或未知项")
    out = out.resolve()
    if out.exists():
        raise FileExistsError(out)
    out.parent.mkdir(parents=True, exist_ok=True)
    seen, split_counts, calibration = {}, {}, []
    with tempfile.TemporaryDirectory(dir=out.parent) as tmp:
        staging = Path(tmp) / "build"
        for split, group_names in plan.items():
            bins = Counter()
            for leaf in ("images", "labels"):
                (staging / leaf / split).mkdir(parents=True)
            for group in group_names:
                samples = images(groups[group] / "images")
                if not samples or len({p.stem for p in samples}) != len(samples):
                    raise ValueError(f"组为空或存在重名图片 {group}")
                for img in samples:
                    lab = groups[group] / "labels" / (img.stem + ".txt")
                    rows = label_rows(lab, len(names))
                    decoded = cv2.imread(str(img))
                    if decoded is None:
                        raise ValueError(f"无法解码 {img}")
                    digest = hashlib.sha256(decoded.tobytes()).digest()
                    if seen.setdefault(digest, split) != split:
                        raise ValueError(f"相同画面跨集合 {img}")
                    stem = hashlib.sha256((group + "/" + img.name).encode()).hexdigest()
                    dest = Path("images") / split / (stem + img.suffix.lower())
                    shutil.copyfile(img, staging / dest)
                    shutil.copyfile(lab, staging / "labels" / split / (stem + ".txt"))
                    bins.update(names[row[0]] for row in rows)
                    if split == "train":
                        calibration.append(str(dest))
            split_counts[split] = dict(bins)
        if not split_counts["train"]:
            raise ValueError("训练集至少需要一个标注目标")
        (staging / "data.yaml").write_text(
            yaml.safe_dump(
                {
                    "path": str(out),
                    "train": "images/train",
                    "val": "images/val",
                    "test": "images/test",
                    "names": names,
                },
                allow_unicode=True,
                sort_keys=False,
            )
        )
        (staging / "calibration_train.txt").write_text("\n".join(calibration) + "\n")
        atomic_json(
            staging / "splits.json", {"groups": plan, "instance_counts": split_counts, "seed": seed}
        )
        os.rename(staging, out)


def main():
    p = argparse.ArgumentParser()
    sub = p.add_subparsers(dest="cmd", required=True)
    a = sub.add_parser("masks")
    a.add_argument("group", type=Path)
    a.add_argument("--mapping", type=Path, help="固定 ID 映射，省略时逐帧读取同名 JSON")
    a.add_argument("--min-pixels", type=int, default=1)
    b = sub.add_parser("prepare")
    b.add_argument("source", type=Path)
    b.add_argument("out", type=Path)
    b.add_argument("--seed", type=int, default=3576)
    b.add_argument("--assignment", type=Path)
    for cmd in (a, b):
        cmd.add_argument("--classes", type=Path, required=True)
    args = p.parse_args()
    names = classes(args.classes)
    if args.cmd == "masks":
        from_masks(args.group, names, args.mapping, args.min_pixels)
    else:
        prepare(args.source, args.out, names, args.seed, args.assignment)
        print(json.dumps(read_json(args.out / "splits.json"), ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
