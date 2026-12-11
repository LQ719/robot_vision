"""Bounded reads under an operator-selected local root. No client-supplied filesystem paths."""

from contextlib import contextmanager
import csv
import io
import json
import math
import os
import re
import stat
from pathlib import Path

IDENT = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,159}\Z")
MIB = 1024 * 1024


def identity(value):
    if not isinstance(value, str) or not IDENT.fullmatch(value):
        raise ValueError("归档标识无效")
    return value


class Files:
    def __init__(self, root):
        self.root = Path(root).resolve()

    @contextmanager
    def stream(self, relative, limit):
        parts = str(relative).split("/")
        for part in parts:
            identity(part)
        flags = os.O_RDONLY | os.O_NOFOLLOW | os.O_CLOEXEC
        directory = os.open(self.root, flags | os.O_DIRECTORY)
        try:
            for part in parts[:-1]:
                child = os.open(part, flags | os.O_DIRECTORY, dir_fd=directory)
                os.close(directory)
                directory = child
            fd = os.open(parts[-1], flags | os.O_NONBLOCK, dir_fd=directory)
            with os.fdopen(fd, "rb") as stream:
                info = os.fstat(fd)
                if not stat.S_ISREG(info.st_mode) or info.st_size > limit:
                    raise ValueError("文件超过限额或类型不受支持")
                yield stream
        finally:
            os.close(directory)

    def read(self, relative, limit):
        with self.stream(relative, limit) as stream:
            value = stream.read(limit + 1)
            if len(value) > limit:
                raise ValueError("文件超过读取限额")
            return value

    def json(self, name, limit=4 * MIB):
        return json.loads(self.read(name, limit))

    def yaml(self, name, limit=2 * MIB):
        import yaml

        data = self.read(name, limit)
        loader = getattr(yaml, "CSafeLoader", yaml.SafeLoader)
        depth = 0
        try:
            for i, event in enumerate(yaml.parse(data, Loader=loader)):
                if isinstance(event, (yaml.SequenceStartEvent, yaml.MappingStartEvent)):
                    depth += 1
                if isinstance(event, (yaml.SequenceEndEvent, yaml.MappingEndEvent)):
                    depth -= 1
                if depth > 32 or i > 400000 or isinstance(event, yaml.AliasEvent):
                    raise ValueError("YAML 嵌套或引用超过归档限制")
            result = yaml.load(data, Loader=loader)
        except yaml.YAMLError as exc:
            raise ValueError("YAML 格式无效") from exc
        if not isinstance(result, dict):
            raise ValueError("归档预期为键值对象")
        return result

    def csv(self, name, limit=4 * MIB):
        return csv.DictReader(io.StringIO(self.read(name, limit).decode("utf-8-sig")))


def finite(v):
    return isinstance(v, (float, int)) and not isinstance(v, bool) and math.isfinite(v)


def clean(v):
    if isinstance(v, float) and not math.isfinite(v):
        return None
    if isinstance(v, dict):
        return {str(k): clean(val) for k, val in v.items()}
    if isinstance(v, list):
        return [clean(val) for val in v]
    return v


def checked_image(data, expected):
    from PIL import Image

    with Image.open(io.BytesIO(data)) as im:
        if im.format != expected or im.width * im.height > 12_000_000:
            raise ValueError("图像类型或像素数超出限制")
        im.verify()
    return data
