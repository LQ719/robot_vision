"""One atomic local JPEG packet per camera mode. The receiver and observer share a monotonic clock."""

import json
import os
import tempfile
import time
from pathlib import Path

from archive_io import Files, MIB, checked_image


def atomic(folder, name, data):
    with tempfile.NamedTemporaryFile(dir=folder, delete=False) as out:
        tmp = Path(out.name)
        try:
            out.write(data)
            out.flush()
            os.replace(tmp, folder / name)
        finally:
            tmp.unlink(missing_ok=True)


class Preview:
    def __init__(self, root):
        self.root = Path(root).resolve() if root else None
        if self.root:
            self.root.mkdir(parents=True, exist_ok=True, mode=0o700)
            self.files = Files(self.root)

    def frame(self, args, session):
        if not self.root or not session or args.get("session") != session:
            raise ValueError("此服务未启用当前实时会话的图像预览")
        kind = args.get("kind", "annotated")
        if kind not in ("raw", "annotated"):
            raise ValueError("图像来源无效")
        key = {k: args.get(k) for k in ("device", "instance", "session")}
        if any(not isinstance(v, str) or not 0 < len(v) <= 128 for v in key.values()):
            raise ValueError("请指定设备、实例与会话")
        now = time.monotonic()
        atomic(
            self.root, "lease-" + kind + ".json", json.dumps(dict(**key, until=now + 3)).encode()
        )
        try:
            packet = self.files.read(kind + ".packet", 2 * MIB + 4096)
        except FileNotFoundError:
            return None
        line, sep, jpg = packet.partition(b"\n")
        if not sep or len(line) > 4096:
            raise ValueError("预览包格式不完整")
        meta = json.loads(line)
        if any(meta.get(k) != v for k, v in key.items()) or not 0 <= now - meta["mono"] <= 3:
            return None
        checked_image(jpg, "JPEG")
        return meta, jpg
