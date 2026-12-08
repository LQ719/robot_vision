import cv2


# 在图像副本上画检测框与文字，预览图和用于后续算法的原图可分别使用。
def preview(rgb, frame):
    im = rgb.copy()
    h, w = im.shape[:2]
    font = cv2.FONT_HERSHEY_SIMPLEX
    stats = frame["metrics"]
    fps = stats.get("detection_fps")
    rate = f"{fps:.1f} FPS" if fps is not None else "waiting for next frame"
    if frame.get("source") == "image_file":
        rate = f"{fps:.1f} FPS (loop)" if fps is not None else "single image"
    status = f"{frame['backend'].upper()}  {stats['inference_ms']:.1f} ms  {rate}"
    if "operating_thresholds" in frame:
        lag = stats.get("sim_header_to_result_ms")
        local = stats.get("local_arrival_to_result_ms")
        delay = f"sim {lag:.0f} ms" if lag is not None else f"local {local:.0f} ms"
        status += f"  n={len(frame['detections'])}  {delay}"
    status_width = cv2.getTextSize(status, font, 0.5, 1)[0][0] + 10
    occupied = [(0, 0, min(w, status_width), 23)]
    captions = []
    for d in frame["detections"]:
        x, y, x2, y2 = (int(v) for v in d["bbox_xyxy"])
        label = f"{d['class']} {d['confidence']:.2f}"
        if d["track_id"] is not None:
            label += f" #{d['track_id']}"
        cv2.rectangle(im, (x, y), (min(w - 1, x2), min(h - 1, y2)), (30, 225, 130), 2)
        width, height = cv2.getTextSize(label, font, 0.44, 1)[0]
        left = max(0, min(x, w - width - 5))
        for top in (y - height - 7, y + 2, y + height + 7, y2 - height - 7, y - 2 * height - 14):
            top = max(0, min(h - height - 7, top))
            right, bottom = left + width + 4, top + height + 6
            if not any(
                left < c and a < right and top < e and b < bottom for a, b, c, e in occupied
            ):
                break
        occupied.append((left, top, right, bottom))
        captions.append((label, left, top, right, bottom, height))
    for label, left, top, right, bottom, height in captions:
        cv2.rectangle(im, (left, top), (right, bottom), (25, 38, 37), -1)
        cv2.putText(
            im, label, (left + 2, top + height + 2), font, 0.44, (255, 255, 255), 1, cv2.LINE_AA
        )
    cv2.rectangle(im, (0, 0), (min(w, status_width), min(h, 23)), (20, 24, 27), -1)
    cv2.putText(im, status, (5, 16), font, 0.5, (255, 255, 255), 1, cv2.LINE_AA)
    return im
