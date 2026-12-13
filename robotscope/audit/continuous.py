"""High-duty model loop with preprocessed file input. Separate from ROS workload."""

import cv2
from base import ROOT, os, save, table
from board import MONO, poll, threading, time
from vision.detector import Detector, letterbox
from vision.settings import config


def main():
    model = Detector(config())
    stop = threading.Event()
    rgb = cv2.cvtColor(
        cv2.imread(str(ROOT.parent / "assets/meeting.jpg")), cv2.COLOR_BGR2RGB
    )
    image, _ = letterbox(rgb, model.size, model.spec["pad_rgb"])
    raw = []
    probes = []
    worker = threading.Thread(target=poll, args=(os.getpid(), raw, probes, stop))
    calls = []
    worker.start()
    try:
        time.sleep(2)
        start = MONO()
        while MONO() - start < 10000 and not stop.is_set():
            before = MONO()
            outputs = model.engine.inference(inputs=[image[None]], data_format=["nhwc"])
            assert outputs is not None
            calls.append([before, MONO()])
        end = MONO()
        time.sleep(4)
    finally:
        stop.set()
        worker.join()
        model.close()
    table(
        "continuous",
        "阶段 mono_ms NPU原文 Hz Core0 Core1 GPU原文 GPU频率 最热温区 读取跨度ms",
        [
            [("idle" if t < start else "loop" if t < end else "drain"), t, *r]
            for t, *r in raw
        ],
    )
    save(
        "continuous.json",
        dict(
            backend=model.backend,
            model_sha256=model.sha,
            start=start,
            end=end,
            calls=len(calls),
            durations_ms=[round(b - a, 4) for a, b in calls],
            temp_abort=bool(end - start < 9900),
        ),
    )
    print(len(calls), len(raw))


if __name__ == "__main__":
    main()
