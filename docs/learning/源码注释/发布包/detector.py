"""同图诊断和板端复用的 RGB 预处理、Rockchip 九输出 DFL 解码与逐类 NMS。"""
import cv2
import numpy as np

SIDE = 640
CUSTOM_PAD = 114
MIN_BOX_SIDE = 3


# 输入保持长宽比缩放到正方形，返回的比例和补边偏移供最后还原原图坐标。
def letterbox(rgb, pad=CUSTOM_PAD):
    h, w = rgb.shape[:2]
    scale = min(SIDE/w, SIDE/h)
    dw, dh = max(1, round(w*scale)), max(1, round(h*scale))
    x, y = (SIDE-dw)//2, (SIDE-dh)//2
    square = np.full((SIDE, SIDE, 3), pad, np.uint8)
    square[y:y+dh, x:x+dw] = cv2.resize(rgb, (dw, dh), interpolation=cv2.INTER_LINEAR)
    return square, (dw/w, dh/h, x, y, w, h)


# 将同一张方图变为浮点 NCHW，供主机侧后端使用。
def tensor(square):
    return np.ascontiguousarray(square.transpose(2, 0, 1)[None], dtype=np.float32)/255


# 每一尺度有回归、分类和辅助三种输出，按训练类数核对通道数和尺度。
def validate_shapes(shapes, nc):
    expected = [(1, channels, grid, grid) for grid in (80, 40, 20) for channels in (64, nc, 1)]
    if [tuple(s) for s in shapes] != expected:
        raise ValueError(f"输出形状或类别数不匹配 {shapes}，预期 {expected}")


# 对每个中心格的四边距离分别解码，类别分支已经给出概率。
def decode_heads(outputs, nc, conf):
    validate_shapes([a.shape for a in outputs], nc)
    results = []
    for i in (0, 3, 6):
        dfl, probs = outputs[i][0], outputs[i+1][0]
        if not (np.issubdtype(dfl.dtype, np.floating) and np.issubdtype(probs.dtype, np.floating)):
            raise ValueError("请用 RKNN Runtime 的反量化输出，或先用对应张量的 scale 和 zero point 还原浮点值")
        if not np.isfinite(probs).all() or probs.min() < -0.001 or probs.max() > 1.001:
            raise ValueError("分类输出必须是反量化后的 sigmoid 概率")
        if not np.isfinite(dfl).all():
            raise ValueError("回归分支包含非有限值")
        classes = probs.argmax(0)
        scores = probs.max(0)
        yy, xx = np.nonzero(scores >= conf)
        if not len(xx):
            continue
        # 每条边是 16 个距离 bin 的分布，减去最大值再求指数可避免溢出。
        dist = dfl[:, yy, xx].reshape(4, 16, -1)
        exp = np.exp(dist-dist.max(axis=1, keepdims=True))
        sides = (exp * np.arange(16)[None, :, None]).sum(1)/exp.sum(1)
        stride = SIDE/probs.shape[1]
        xyxy = np.stack([xx+0.5-sides[0], yy+0.5-sides[1], xx+0.5+sides[2], yy+0.5+sides[3]], axis=1)*stride
        results.append(np.column_stack([xyxy, scores[yy, xx], classes[yy, xx]]))
    return np.concatenate(results) if results else np.empty((0, 6))


# PyTorch 原生头给出中心、宽高和类概率，这条路径直接整理成统一的候选行。
def decode_pt(output, nc, conf):
    if output.ndim != 3 or output.shape[0:2] != (1, 4+nc):
        raise ValueError(f"YOLOv8 detect 输出形状异常 {output.shape}")
    values = output[0].T
    cls = values[:, 4:].argmax(1)
    score = values[np.arange(len(cls)), 4+cls]
    keep = score >= conf
    xy, half = values[keep, :2], values[keep, 2:4]/2
    return np.column_stack([xy-half, xy+half, score[keep], cls[keep]])


# 交集只取实际重叠的长宽，用并集归一化后才能比较不同尺寸的框。
def iou(box, boxes):
    overlap = np.maximum(0, np.minimum(box[2:4], boxes[:, 2:4])-np.maximum(box[:2], boxes[:, :2])).prod(1)
    union = np.prod(box[2:4]-box[:2]) + (boxes[:, 2:4]-boxes[:, :2]).prod(1) - overlap
    return overlap / np.maximum(union, 1e-12)


# 在同一类别内按分数保留代表框，再减去补边、除以实际缩放比例，返回原图像素。
def postprocess(rows, geometry, nms=0.45, min_side=0):
    sx, sy, x, y, w, h = geometry
    picked = []
    for cls in np.unique(rows[:, 5]):
        ids = np.flatnonzero(rows[:, 5] == cls)
        order = ids[np.argsort(-rows[ids, 4], kind="stable")]
        while order.size:
            top = order[0]
            picked.append(top)
            rest = order[1:]
            order = rest[iou(rows[top], rows[rest]) <= nms]
    selected = rows[sorted(picked, key=lambda i: -rows[i, 4])[:300]].copy()
    selected[:, [0, 2]] = np.clip((selected[:, [0, 2]]-x)/sx, 0, w)
    selected[:, [1, 3]] = np.clip((selected[:, [1, 3]]-y)/sy, 0, h)
    extent = np.minimum(selected[:, 2]-selected[:, 0], selected[:, 3]-selected[:, 1])
    # 自定义训练框要求至少 3×3 像素，裁掉人工填边后同样去除亚像素残条。
    return selected[(extent > 0) & (extent >= min_side)]


def draw_predictions(rgb, detections, names, caption=""):
    """从 RGB 绘制预测，返回可直接交给 OpenCV 编码的 BGR 图。"""
    img = cv2.cvtColor(rgb, cv2.COLOR_RGB2BGR)
    for x, y, r, b, score, cls in detections:
        cv2.rectangle(img, (int(x), int(y)), (int(r), int(b)), (50, 230, 120), 2)
        cv2.putText(img, f"{names[int(cls)]} {score:.2f}", (int(x), max(18, int(y))),
                    cv2.FONT_HERSHEY_SIMPLEX, 0.5, (20, 220, 255), 1, cv2.LINE_AA)
    if caption:
        cv2.putText(img, caption, (5, img.shape[0]-8), cv2.FONT_HERSHEY_SIMPLEX, 0.5,
                    (100, 250, 250), 1, cv2.LINE_AA)
    return img
