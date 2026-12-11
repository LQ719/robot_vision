"""Isolated DDS JPEG publishers and a real local HTTP receiver, no motion topics."""

import io
import json
import os
import signal
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from urllib import request, parse
from test_integration import free_port

ROOT = Path(__file__).resolve().parents[1]


def main():
    try:
        import rclpy
        from sensor_msgs.msg import CompressedImage
        from rclpy.qos import qos_profile_sensor_data
        from PIL import Image
    except ImportError:
        return 77
    os.environ.update(ROS_DOMAIN_ID="218", ROS_LOCALHOST_ONLY="1")
    http = request.build_opener(request.ProxyHandler({}))
    with tempfile.TemporaryDirectory() as tmp:
        tmp = Path(tmp)
        web, tcp = free_port(), free_port()
        while web == tcp:
            tcp = free_port()
        url = f"http://127.0.0.1:{web}"
        children = []
        node = None
        try:
            children.append(
                subprocess.Popen(
                    [
                        ROOT / "scripts/run",
                        "local",
                        "--port",
                        str(web),
                        "--telemetry-port",
                        str(tcp),
                        "--db",
                        tmp / "preview.sqlite",
                        "--preview-root",
                        tmp / "preview",
                        "--device",
                        "preview-fixture",
                    ]
                )
            )

            def get(route):
                return http.open(url + route, timeout=2)

            def wait(fn, seconds):
                end = time.monotonic() + seconds
                while time.monotonic() < end:
                    try:
                        v = fn()
                        if v:
                            return v
                    except OSError:
                        pass
                    time.sleep(0.08)
                raise AssertionError("timed out " + fn.__name__)

            with wait(lambda: get("/api/status"), 6) as res:
                session = json.load(res)["session"]

            def device():
                with get("/api/devices?session=" + session) as res:
                    rows = json.load(res)
                    return rows[0]["instance"] if rows else None

            inst = wait(device, 6)
            target = dict(device="preview-fixture", instance=inst, session=session)
            children.append(
                subprocess.Popen(
                    [
                        ROOT / "scripts/run",
                        "preview",
                        "--device",
                        target["device"],
                        "--instance",
                        inst,
                        "--session",
                        session,
                        "--output",
                        tmp / "preview",
                        "--annotated-topic",
                        "/robotscope_test/annotated",
                        "--raw-topic",
                        "/robotscope_test/camera",
                        "--hz",
                        "2",
                        "--width",
                        "320",
                    ]
                )
            )
            rclpy.init()
            node = rclpy.create_node("rs_preview_test")
            pub = node.create_publisher(
                CompressedImage, "/robotscope_test/annotated", qos_profile_sensor_data
            )
            raw = node.create_publisher(
                CompressedImage, "/robotscope_test/camera", qos_profile_sensor_data
            )
            msg = CompressedImage(
                format="jpeg", data=(ROOT.parent / "validation/meeting_npu.jpg").read_bytes()
            )
            msg.header.frame_id = "fixture_optical"
            assert not pub.get_subscription_count()
            route = "/api/preview?" + parse.urlencode(dict(**target, kind="annotated"))
            frames = {}
            start = time.monotonic()

            def frame():
                msg.header.stamp = node.get_clock().now().to_msg()
                pub.publish(msg)
                with get(route) as res:
                    if res.status == 204:
                        return False
                    meta = json.loads(parse.unquote(res.headers["X-Frame-Info"]))
                    assert (
                        meta["frame"] == "fixture_optical"
                        and meta["instance"] == inst
                        and max(meta["width"], meta["height"]) <= 320
                    )
                    content = res.read()
                    with Image.open(io.BytesIO(content)) as jpeg:
                        assert jpeg.format == "JPEG" and jpeg.size == (
                            meta["width"],
                            meta["height"],
                        )
                        jpeg.verify()
                    frames[meta["stamp_ns"]] = len(content)
                return len(frames) >= 4

            wait(frame, 10)
            elapsed = time.monotonic() - start
            assert raw.get_subscription_count() == 0
            wait(lambda: pub.get_subscription_count() == 0, 6)
            with get(route) as res:
                assert res.status == 204
            print(
                json.dumps(
                    dict(
                        test="isolated DDS JPEG",
                        frames=len(frames),
                        jpeg_bytes=sum(frames.values()),
                        including_discovery_s=round(elapsed, 3),
                        max_width=320,
                        requested_hz=2,
                        unused_raw_subscriptions=raw.get_subscription_count(),
                    )
                )
            )
        finally:
            if node:
                node.destroy_node()
                rclpy.try_shutdown()
            for child in reversed(children):
                if child.poll() is None:
                    child.send_signal(signal.SIGTERM)
                child.wait(9)
    return 0


if __name__ == "__main__":
    sys.exit(main())
