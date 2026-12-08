import json
import re
import uuid
from pathlib import Path

from .rosio import jpeg, stamp_ns


class Capture:
    def __init__(self, node, cfg, root, group):
        if not re.fullmatch(r"[\w-]+", group):
            raise ValueError("采集组名仅允许文字、数字、连字符和下划线")
        self.directory = Path(root) / group
        (self.directory / "images").mkdir(parents=True, exist_ok=True)
        self.meta = (self.directory / "frames.jsonl").open("a", encoding="utf-8", buffering=1)
        self.quality = 95
        node.get_logger().info(f"采集到 {self.directory}，人工或实例掩膜标注后才进入数据集")

    # 将原图与对应的曝光戳、采集组一同保存，训练时可按组拆分相邻帧。
    def consume(self, msg, topic, gen, arrival, rgb, dropped):
        stamp = stamp_ns(msg.header)
        name = f"{stamp}-{uuid.uuid4().hex[:12]}.jpg"
        (self.directory / "images" / name).write_bytes(jpeg(rgb, self.quality))
        self.meta.write(
            json.dumps(
                {
                    "image": name,
                    "stamp_ns": stamp,
                    "frame_id": msg.header.frame_id,
                    "topic": topic,
                    "size_wh": [rgb.shape[1], rgb.shape[0]],
                }
            )
            + "\n"
        )

    def close(self):
        self.meta.close()
