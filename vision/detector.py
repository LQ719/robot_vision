import hashlib
import importlib.util
import time
from pathlib import Path

import cv2
import numpy as np

from .settings import read_json


# 等比缩放后居中补边，同时返回实际偏移和横纵缩放率，解码时用它们还原原图坐标。
def letterbox(rgb, size, color):
    """Return RGB uint8 and the exact inverse of the rounded pixel resize."""
    h, w = rgb.shape[:2]
    iw, ih = size
    ratio = min(iw / w, ih / h)
    rw, rh = max(1, round(w * ratio)), max(1, round(h * ratio))
    left, top = (iw - rw) // 2, (ih - rh) // 2
    canvas = np.full((ih, iw, 3), color, dtype=np.uint8)
    canvas[top : top + rh, left : left + rw] = cv2.resize(
        rgb, (rw, rh), interpolation=cv2.INTER_LINEAR
    )
    return canvas, (left, top, rw / w, rh / h)


def iou_one(box, others):
    low = np.maximum(box[:2], others[:, :2])
    high = np.minimum(box[2:], others[:, 2:])
    inter = np.prod(np.maximum(0, high - low), axis=1)
    area = np.prod(box[2:] - box[:2]) + np.prod(others[:, 2:] - others[:, :2], axis=1)
    return inter / np.maximum(area - inter, 1e-8)


# 每个尺度有四边距离分布和类别概率。把距离分布的期望换成像素距离，再构造候选框。
def decode(outputs, labels, size, transform, image_shape, confidence, nms_iou, limit):
    if outputs is None or len(outputs) not in (6, 9):
        raise ValueError("需要 YOLOv8 的三组 DFL、分类分支 (6/9 输出)")
    candidates = []
    group = len(outputs) // 3
    for level, stride in enumerate((8, 16, 32)):
        reg, cls = outputs[level * group : level * group + 2]
        h, w = size[1] // stride, size[0] // stride
        if reg.shape != (1, 64, h, w) or cls.shape != (1, len(labels), h, w):
            raise ValueError(f"stride {stride}: {reg.shape}, {cls.shape} 与模型清单不符")
        if group == 3 and outputs[level * group + 2].shape != (1, 1, h, w):
            raise ValueError("类别汇总张量形状错误")
        if not np.isfinite(cls).all() or cls.min() < -0.03 or cls.max() > 1.03:
            raise ValueError("分类输出必须是 sigmoid 后的浮点概率")
        # 每个格点先取最可信的类别，用置信阈值缩小后续解码和 NMS 的候选集。
        scores = cls[0].max(axis=0)
        y, x = np.nonzero(scores >= confidence)
        if not len(x):
            continue
        logits = reg[0][:, y, x].T.astype(np.float32).reshape(-1, 4, 16)
        probs = np.exp(logits - logits.max(axis=2, keepdims=True))
        dist = (probs @ np.arange(16, dtype=np.float32)) / probs.sum(axis=2)
        centers = np.stack((x + 0.5, y + 0.5), axis=1)
        boxes = np.column_stack((centers - dist[:, :2], centers + dist[:, 2:])) * stride
        classes = np.argmax(cls[0][:, y, x], axis=0)
        candidates.append((boxes, np.clip(scores[y, x], 0, 1), classes))
    if not candidates:
        return []
    boxes, scores, classes = (np.concatenate(parts) for parts in zip(*candidates))
    left, top, sx, sy = transform
    boxes[:, 0::2] = np.clip((boxes[:, 0::2] - left) / sx, 0, image_shape[1])
    boxes[:, 1::2] = np.clip((boxes[:, 1::2] - top) / sy, 0, image_shape[0])
    valid = np.all(boxes[:, 2:] > boxes[:, :2], axis=1)
    order = np.flatnonzero(valid)
    order = order[np.argsort(-scores[order], kind="stable")]
    found = []
    while len(order) and len(found) < limit:
        i = order[0]
        found.append(
            {
                "class_id": int(classes[i]),
                "class": labels[classes[i]],
                "confidence": round(float(scores[i]), 5),
                "bbox_xyxy": boxes[i].round(2).tolist(),
                "track_id": None,
                "object_id": None,
                "map_position": None,
            }
        )
        rest = order[1:]
        overlaps = (classes[rest] == classes[i]) & (iou_one(boxes[i], boxes[rest]) > nms_iou)
        order = rest[~overlaps]
    return found


# 从模型清单确定输入布局、类别顺序和对应的解码器，这三者必须与权重配套。
class Detector:
    def __init__(self, cfg):
        self.cfg = cfg
        path = Path(cfg["manifest"])
        self.spec = read_json(path)
        if self.spec["contract"] != "yolov8-dfl-v1":
            raise ValueError("未知模型输出协议")
        self.size = tuple(self.spec["input_size"])
        self.labels = self.spec["labels"]
        self.release_decoder = None
        # 五类发布解码器按文件摘要校验，确保运行的后处理与训练发布时的约定一致。
        if self.spec.get("release_decoder"):
            source = path.parent / self.spec["release_decoder"]
            if (
                hashlib.sha256(source.read_bytes()).hexdigest()
                != self.spec["release_decoder_sha256"]
            ):
                raise ValueError("发布版解码器校验失败")
            module_spec = importlib.util.spec_from_file_location("indoor_published_decoder", source)
            self.release_decoder = importlib.util.module_from_spec(module_spec)
            module_spec.loader.exec_module(self.release_decoder)
        if (
            len(self.size) != 2
            or any(n <= 0 or n % 32 for n in self.size)
            or not self.labels
            or len(set(self.labels)) != len(self.labels)
        ):
            raise ValueError("无效的模型尺寸或类别表")
        self.backend = cfg["backend"]
        if self.backend not in ("cpu", "npu"):
            raise ValueError(f"未知推理后端 {self.backend}")
        key = "onnx" if self.backend == "cpu" else "rknn"
        self.model = path.parent / self.spec[key]
        self.sha = hashlib.sha256(self.model.read_bytes()).hexdigest()
        expected = self.spec.get(key + "_sha256")
        if expected and self.sha != expected:
            raise ValueError(f"{self.model} 的 SHA-256 与类别清单不匹配")
        self.engine = None
        if self.backend == "cpu":
            import onnxruntime as ort

            options = ort.SessionOptions()
            options.intra_op_num_threads = cfg["cpu_threads"]
            self.engine = ort.InferenceSession(
                str(self.model), options, providers=["CPUExecutionProvider"]
            )
            (inp,) = self.engine.get_inputs()
            if inp.shape != [1, 3, self.size[1], self.size[0]] or inp.type != "tensor(float)":
                raise ValueError(f"不支持的 ONNX 输入 {inp.shape} {inp.type}")
            self.input_name = inp.name
            self.io = {
                "native_input": inp.shape,
                "feed": "RGB float32 NCHW /255",
                "runtime": f"ONNX Runtime {ort.__version__} CPUExecutionProvider",
            }
        else:
            from rknnlite.api import RKNNLite

            self.engine = RKNNLite()
            try:
                if self.engine.load_rknn(str(self.model)) != 0 or self.engine.init_runtime() != 0:
                    raise RuntimeError("RKNN 初始化失败，请检查目标芯片、Runtime 和设备权限")
                attr = self.engine.rknn_runtime.get_tensor_attr(0)
                shape = list(attr.dims[: attr.n_dims])
                w, h = self.size
                if shape != {0: [1, 3, h, w], 1: [1, h, w, 3]}.get(attr.fmt):
                    raise ValueError(f"RKNN 原生输入 {shape} (fmt={attr.fmt}) 与模型清单不符")
                self.io = {
                    "native_input": shape,
                    "native_dtype_enum": int(attr.type),
                    "feed": "RGB uint8 NHWC; normalization embedded in RKNN",
                    "runtime": self.engine.get_sdk_version().strip(),
                }
            except BaseException:
                self.close()
                raise

    # 对外接收 RGB 的 H×W×3 字节数组。在 CPU 和 NPU 分支分别组装后端要求的布局。
    def detect(self, rgb):
        if rgb.ndim != 3 or rgb.shape[2] != 3 or rgb.dtype != np.uint8:
            raise ValueError("检测器需要 RGB HWC uint8")
        start = time.perf_counter_ns()
        if self.release_decoder is None:
            canvas, inverse = letterbox(rgb, self.size, self.spec["pad_rgb"])
        else:
            canvas, inverse = self.release_decoder.letterbox(rgb, tuple(self.spec["pad_rgb"]))
        if self.backend == "cpu":
            tensor = np.ascontiguousarray(canvas.transpose(2, 0, 1)[None], dtype=np.float32) / 255
            tick = time.perf_counter_ns()
            outputs = self.engine.run(None, {self.input_name: tensor})
        else:
            tick = time.perf_counter_ns()
            outputs = self.engine.inference(inputs=[canvas[None]], data_format=["nhwc"])
        finish = time.perf_counter_ns()
        if self.release_decoder is None:
            found = decode(
                outputs,
                self.labels,
                self.size,
                inverse,
                rgb.shape,
                self.cfg["confidence"],
                self.cfg["nms_iou"],
                self.cfg["max_detections"],
            )
        else:
            rows = self.release_decoder.decode_heads(
                outputs, len(self.labels), self.cfg["confidence"]
            )
            boxes = self.release_decoder.postprocess(
                rows, inverse, self.cfg["nms_iou"], self.spec["min_side"]
            )
            found = [
                {
                    "class_id": int(cid),
                    "class": self.labels[int(cid)],
                    "confidence": round(float(score), 5),
                    "bbox_xyxy": [round(float(v), 2) for v in (x, y, r, b)],
                    "track_id": None,
                    "object_id": None,
                    "map_position": None,
                }
                for x, y, r, b, score, cid in boxes[: self.cfg["max_detections"]]
            ]
        if "outputs" not in self.io:
            self.io["outputs"] = [list(o.shape) for o in outputs]
        done = time.perf_counter_ns()
        self.stage_ns = (start, tick, finish, done)
        # 预处理、后端调用与后处理分开计时，便于分辨慢在数据搬运还是模型本身。
        return found, {
            "preprocess_ms": round((tick - start) / 1e6, 2),
            "inference_ms": round((finish - tick) / 1e6, 2),
            "postprocess_ms": round((done - finish) / 1e6, 2),
            "detection_ms": round((done - start) / 1e6, 2),
        }

    def close(self):
        if self.backend == "npu" and self.engine is not None:
            self.engine.release()
        self.engine = None
