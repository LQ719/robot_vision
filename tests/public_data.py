"""Reproduce deployment smoke tests using public photographs and original COCO labels."""

import argparse
import hashlib
import time
from pathlib import Path
from urllib.request import urlopen
from zipfile import ZipFile

from training.dataset import prepare
from vision.settings import ROOT, atomic_json, read_json


def download(url):
    for attempt in range(3):
        try:
            with urlopen(url, timeout=45) as stream:
                return stream.read()
        except OSError:
            if attempt == 2:
                raise
            time.sleep(1 + attempt)


# 获取公开校准图并核对已有文件，一致的输入便于复测量化流程。
def public_calibration(dest):
    base = "https://raw.githubusercontent.com/airockchip/rknn_model_zoo/837db8e992815ff8647eadb709f07067f4bc3a71/datasets/COCO/"
    files = download(base + "coco_subset_20.txt").decode().splitlines()
    local = []
    for key in files:
        name = Path(key).name
        data = download(base + key.removeprefix("./"))
        target = dest / name
        if target.exists() and target.read_bytes() != data:
            raise ValueError(f"已有图片内容与上游不符 {target}")
        target.write_bytes(data)
        local.append(name)
    (dest / "images.txt").write_text("\n".join(local) + "\n")


# 从经过摘要验证的数据包构造小型分组数据，供训练和评测流程冒烟使用。
def smoke_dataset(dest, archive):
    if not archive:
        archive = dest / "coco128.zip"
        url = "https://github.com/ultralytics/assets/releases/download/v0.0.0/coco128.zip"
        archive.write_bytes(download(url))
    if (
        hashlib.sha256(archive.read_bytes()).hexdigest()
        != "61e5e3028863d8ffc3b81d6a514603954889f0edd5e4b44c4ce60b2da99aeb8e"
    ):
        raise ValueError("公开数据包校验失败")
    coco_classes = read_json(ROOT / "models/coco.json")["labels"]
    names = ["bottle", "chair", "dining table"]
    subset = {coco_classes.index(n): i for i, n in enumerate(names)}
    with ZipFile(archive) as z:
        (dest / "LICENSE.coco128").write_bytes(z.read("coco128/LICENSE"))
        boxes = {}
        for path in sorted(z.namelist()):
            if "/labels/train2017/" in path and path.endswith(".txt"):
                selected = []
                for row in z.read(path).decode().splitlines():
                    parts = row.split()
                    if parts and int(parts[0]) in subset:
                        selected.append((subset[int(parts[0])], parts[1:]))
                boxes[Path(path).stem] = selected
        remaining = list(boxes)
        assignment = {}
        for split in ("test", "val", "train"):
            selected = []
            for cls in range(len(names)):
                candidates = [k for k in remaining if any(i == cls for i, _ in boxes[k])]
                for k in candidates[: 2 if split == "train" else 1]:
                    remaining.remove(k)
                    selected.append(k)
            negative = next(k for k in remaining if not boxes[k])
            remaining.remove(negative)
            selected.append(negative)
            assignment[split] = selected
            for k in selected:
                group = dest / "source" / k
                (group / "images").mkdir(parents=True)
                (group / "labels").mkdir()
                (group / "images" / (k + ".jpg")).write_bytes(
                    z.read("coco128/images/train2017/" + k + ".jpg")
                )
                (group / "labels" / (k + ".txt")).write_text(
                    "".join(f"{i} {' '.join(b)}\n" for i, b in boxes[k])
                )
    atomic_json(dest / "assignment.json", assignment)
    atomic_json(dest / "classes.json", names)
    prepare(dest / "source", dest / "dataset", names, 3576, dest / "assignment.json")


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("mode", choices=["calibration", "dataset"])
    p.add_argument("out", type=Path)
    p.add_argument("--archive", type=Path)
    args = p.parse_args()
    args.out.mkdir(parents=True, exist_ok=args.mode == "calibration")
    if args.mode == "calibration":
        public_calibration(args.out)
    else:
        smoke_dataset(args.out, args.archive)
