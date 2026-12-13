"""Capture a dedicated, local, monitored-only session. No A/B conclusion."""

from board_check import ROOT, WORK, board, capture, log, safe, sampler

# isort: split
import json
import os
import signal
import sys
import time
from types import SimpleNamespace

sys.path.insert(0, str(ROOT / "scripts"))
import benchmark


def main():
    os.environ.update(
        ROS_LOCALHOST_ONLY="1",
        ROS_DOMAIN_ID="187",
        ROBOTSCOPE_TRACE="rs-archive-" + str(os.getpid()),
    )
    import rclpy

    with board.contextlib.ExitStack() as stack:
        rclpy.init()
        stack.callback(rclpy.try_shutdown)
        n = rclpy.create_node("archive_check")
        stack.callback(n.destroy_node)
        time.sleep(0.5)
        if n.get_node_names() != ["archive_check"]:
            raise RuntimeError("ROS domain occupied")
    log("short-start")
    folder = WORK / "short"
    folder.mkdir(mode=0o700)

    def guard(*args):
        if not safe(capture()):
            raise RuntimeError("stopped")

    with sampler(folder):
        signal.signal(signal.SIGALRM, guard)
        signal.setitimer(signal.ITIMER_REAL, 1, 1)
        try:
            result = benchmark.stage(
                SimpleNamespace(backend="npu", seconds=6), True, folder / "on"
            )
            (folder / "benchmark.json").write_text(json.dumps(result))
            print(result["outputs"], result["samples"])
        finally:
            signal.setitimer(signal.ITIMER_REAL, 0)
    log("short-end")


if __name__ == "__main__":
    main()
