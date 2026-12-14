#!/usr/bin/env python3
"""Demand-driven JPEG display bridge. Subscriptions expire when the browser closes its preview."""

import argparse
import io
import json
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "server"))
from preview import atomic
from archive_io import Files


def main():
    import rclpy
    from PIL import Image
    from rclpy.qos import qos_profile_sensor_data
    from sensor_msgs.msg import CompressedImage, Image as RosImage

    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--output", type=Path, required=True)
    for name in ("device", "instance", "session"):
        p.add_argument("--" + name, required=True)
    p.add_argument("--annotated-topic", default="/robot_vision/preview/compressed")
    p.add_argument("--raw-topic", default="/robot_vision/camera/compressed")
    p.add_argument("--raw-type", choices=["compressed", "image"], default="compressed")
    p.add_argument("--hz", type=float, default=1)
    p.add_argument("--width", type=int, default=640)
    p.add_argument("--quality", type=int, default=75)
    args, rosargs = p.parse_known_args()
    if not (0 < args.hz <= 5 and 64 <= args.width <= 1280 and 25 <= args.quality <= 95):
        p.error("preview requires 0 < hz <= 5, width 64..1280, quality 25..95")
    args.output.mkdir(parents=True, exist_ok=True, mode=0o700)
    files = Files(args.output)
    identity = {k: getattr(args, k) for k in ("device", "instance", "session")}
    topics = {"raw": args.raw_topic, "annotated": args.annotated_topic}
    subs = {}
    last = {}
    leases = {}
    rclpy.init(args=rosargs)
    node = rclpy.create_node("robotscope_preview")

    def callback(kind, msg):
        now = time.monotonic()
        if now >= leases.get(kind, 0) or now - last.get(kind, 0) < 1 / args.hz:
            return
        last[kind] = now
        try:
            if isinstance(msg, CompressedImage):
                if len(msg.data) > 4 * 1024 * 1024:
                    return
                im = Image.open(io.BytesIO(bytes(msg.data)))
                if im.format != "JPEG" or im.width * im.height > 8000000:
                    return
            else:
                if (
                    msg.encoding not in ("rgb8", "bgr8", "mono8")
                    or msg.width * msg.height > 8000000
                    or len(msg.data) > 24 * 1024 * 1024
                ):
                    return
                channels = 1 if msg.encoding == "mono8" else 3
                if len(msg.data) < msg.height * msg.step or msg.step < msg.width * channels:
                    return
                im = Image.frombytes(
                    "L" if channels == 1 else "RGB",
                    (msg.width, msg.height),
                    bytes(msg.data),
                    "raw",
                    {"rgb8": "RGB", "bgr8": "BGR", "mono8": "L"}[msg.encoding],
                    msg.step,
                )
            with im:
                if (
                    isinstance(msg, CompressedImage)
                    and max(im.size) <= args.width
                    and len(msg.data) <= 2 * 1024 * 1024
                ):
                    jpg = bytes(msg.data)
                else:
                    im.thumbnail(
                        (args.width, args.width),
                        Image.Resampling.BILINEAR
                        if hasattr(Image, "Resampling")
                        else Image.BILINEAR,
                    )
                    out = io.BytesIO()
                    im.convert("RGB").save(out, "JPEG", quality=args.quality)
                    jpg = out.getvalue()
                stamp = msg.header.stamp
                meta = dict(
                    **identity,
                    topic=topics[kind],
                    frame=msg.header.frame_id[:128],
                    stamp_ns=str(stamp.sec * 1000000000 + stamp.nanosec),
                    mono=now,
                    width=im.width,
                    height=im.height,
                )
                atomic(
                    args.output,
                    kind + ".packet",
                    json.dumps(meta).encode() + b"\n" + jpg,
                )
        except (ValueError, OSError, RuntimeError) as exc:
            node.get_logger().warning(str(exc), throttle_duration_sec=5)

    try:
        next_check = 0
        while rclpy.ok():
            now = time.monotonic()
            if now >= next_check:
                next_check = now + 0.4
                for kind, topic in topics.items():
                    try:
                        lease = files.json("lease-" + kind + ".json", 4096)
                    except (OSError, ValueError):
                        lease = {}
                    active = (
                        all(lease.get(k) == v for k, v in identity.items())
                        and now < lease.get("until", 0) <= now + 3.1
                    )
                    leases[kind] = lease.get("until", 0) if active else 0
                    if active and kind not in subs:
                        typ = (
                            RosImage
                            if kind == "raw" and args.raw_type == "image"
                            else CompressedImage
                        )
                        subs[kind] = node.create_subscription(
                            typ,
                            topic,
                            lambda msg, k=kind: callback(k, msg),
                            qos_profile_sensor_data,
                        )
                    if not active and kind in subs:
                        node.destroy_subscription(subs.pop(kind))
            rclpy.spin_once(node, timeout_sec=0.1)
    except KeyboardInterrupt:
        pass
    finally:
        node.destroy_node()
        rclpy.try_shutdown()


if __name__ == "__main__":
    main()
