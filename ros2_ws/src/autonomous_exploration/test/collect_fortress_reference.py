#!/usr/bin/env python3
"""在运行 Fortress 的 WSL 主机执行，仅读取启动文件、场景和离线评价资产。"""
import argparse
import json
import os
import tarfile
from pathlib import Path


# 在仿真电脑收集本次实际世界与模型资源，离线评价时可按文件摘要追溯来源。
def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("workspace", type=Path)
    ap.add_argument("archive", type=Path)
    ap.add_argument("--runtime", type=Path)
    ap.add_argument("--reference", type=Path, action="append", default=[])
    args = ap.parse_args()
    ws = args.workspace.expanduser().resolve()
    if not (ws / "src").is_dir():
        ap.error(f"没有找到 {ws}/src")
    assets = {}
    manifest = {"workspace": str(ws), "processes": [], "paths": {}}
    suffixes = {".sdf", ".world", ".urdf", ".xacro", ".dae", ".stl", ".obj", ".config",
                ".launch", ".yaml", ".yml", ".pgm", ".xml", ".py", ".png"}
    skip = {".git", "__pycache__", ".venv", "site-packages", "node_modules", "log"}

    # 把真实文件路径和归档内名称分开记录，使资料移动后仍能定位模型。
    def add(path, name):
        if path.is_file():
            assets[name] = path
            manifest["paths"][name] = str(path.resolve())

    for prefix, root in [("src", ws / "src"), ("install", ws / "install"), ("runtime", args.runtime)]:
        if root is None or not root.is_dir():
            continue
        for folder, dirs, files in os.walk(root):
            dirs[:] = [d for d in dirs if d not in skip]
            for file in files:
                p = Path(folder) / file
                if p.suffix.lower() in suffixes:
                    add(p, str(Path(prefix) / p.relative_to(root)))
    # 只记录仿真/launch 进程与 world、spawn 相关的参数。临时生成的场景按实际命令行取回。
    for proc in Path("/proc").glob("[0-9]*/cmdline"):
        try:
            argv = proc.read_bytes().decode(errors="replace").strip("\0").split("\0")
            if not any("simulation.launch.py" in a or "ign gazebo" in a or
                       Path(a).name in ("ign", "gz", "ign-gazebo-server") for a in argv):
                continue
            flags = [a for a in argv if a.endswith((".sdf", ".world", "simulation.launch.py"))
                     or a.startswith(("world:=", "world_file:=", "x:=", "y:=", "yaw:="))]
            if flags:
                manifest["processes"].append({"pid": proc.parent.name, "scene_args": flags})
            for arg in flags:
                p = Path(arg.split(":=")[-1])
                if not p.is_absolute():
                    p = (proc.parent / "cwd" / p).resolve()
                if p.suffix in {".sdf", ".world"}:
                    add(p, "active/" + proc.parent.name + "/" + p.name)
        except (OSError, ValueError):
            continue
    # 可显式指定 workspace 之外的参考栅格。图片与 yaml 保持相对路径。
    for i, ref in enumerate(args.reference):
        ref = ref.expanduser().resolve()
        add(ref, f"reference/{i}/{ref.name}")
        if ref.suffix in (".yaml", ".yml"):
            import yaml
            data = yaml.safe_load(ref.read_text())
            if isinstance(data, dict) and "image" in data:
                image = ref.parent / data["image"]
                add(image, f"reference/{i}/{image.name}")
    from io import BytesIO
    with tarfile.open(args.archive, "w:gz", dereference=True) as tar:
        for name, path in sorted(assets.items()):
            tar.add(path, arcname=name, recursive=False)
        contents = json.dumps(manifest, indent=2, ensure_ascii=False).encode()
        info = tarfile.TarInfo("manifest.json")
        info.size = len(contents)
        tar.addfile(info, BytesIO(contents))
    print(f"{len(assets)} 个文件，{args.archive}，{args.archive.stat().st_size} 字节")


if __name__ == "__main__":
    main()
