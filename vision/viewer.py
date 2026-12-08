import json
import time
from io import BytesIO

import rclpy
from PIL import Image
from rclpy.executors import ExternalShutdownException
from sensor_msgs.msg import CompressedImage
from std_msgs.msg import String

from .rosio import SCENE_QOS, SENSOR_QOS, stamp_ns
from .settings import atomic_json


# 同时订阅预览、逐帧检测和场景清单，按显示模式决定保存文件或更新窗口。
def view(cfg, headless, save, frames, scene_json):
    rclpy.init()
    node = rclpy.create_node("robot_vision_viewer")
    state = {
        "jpeg": None,
        "version": 0,
        "result": None,
        "arrival": None,
        "scene": None,
        "scene_changed": False,
        "shown_session": None,
    }

    def image_cb(msg):
        state.update(
            jpeg=bytes(msg.data),
            version=state["version"] + 1,
            arrival=time.monotonic(),
            image_ns=stamp_ns(msg.header),
            image_frame=msg.header.frame_id,
        )
        if save:
            save.parent.mkdir(parents=True, exist_ok=True)
            save.write_bytes(state["jpeg"])

    def result_cb(msg):
        state["result"] = json.loads(msg.data)
        if headless:
            f = state["result"]
            print(f"{f['sequence']} {f['backend']} {f['metrics']} {f['counts']}", flush=True)

    def scene_cb(msg):
        current = json.loads(msg.data)
        state.update(scene=current, scene_changed=True)
        if scene_json:
            atomic_json(scene_json, current)

    def finished():
        return (
            frames
            and state["version"] >= frames
            and state["result"] is not None
            and (scene_json is None or state["scene"] is not None)
        )

    node.create_subscription(CompressedImage, cfg["preview_topic"], image_cb, SENSOR_QOS)
    node.create_subscription(String, cfg["results_topic"], result_cb, 1)
    node.create_subscription(String, cfg["scene_topic"], scene_cb, SCENE_QOS)
    display_ack = None
    if cfg.get("display_latency_topic") and not headless:
        from rosgraph_msgs.msg import Clock

        def clock_cb(msg):
            state["clock_ns"] = msg.clock.sec * 10**9 + msg.clock.nanosec
            state["clock_received"] = time.monotonic()

        node.create_subscription(Clock, cfg["sensors"]["clock"], clock_cb, SENSOR_QOS)
        display_ack = node.create_publisher(String, cfg["display_latency_topic"], 1)
        state["last_ack"] = 0.0
    root = None
    try:
        if headless:
            while rclpy.ok() and not finished():
                rclpy.spin_once(node, timeout_sec=0.25)
            return
        import tkinter as tk
        from tkinter import ttk
        from PIL import ImageTk

        root = tk.Tk()
        root.title("机器人视觉")
        canvas = tk.Label(root, text="正在等待机器人摄像头…")
        canvas.pack(side="left", expand=True, fill="both")
        side = ttk.Frame(root)
        side.pack(side="right", fill="y")
        panel = tk.Label(side, justify="left", anchor="nw", padx=12, pady=8)
        panel.pack(fill="x")
        listing = ttk.Treeview(
            side, columns=("id", "class", "observations", "position"), show="headings", height=10
        )
        for key, title, width in [
            ("id", "物体 ID", 90),
            ("class", "类别", 90),
            ("observations", "观测次数", 70),
            ("position", "地图坐标 (m)", 135),
        ]:
            listing.heading(key, text=title)
            listing.column(key, width=width)
        scrollbar = ttk.Scrollbar(side, orient="vertical", command=listing.yview)
        scrollbar.pack(side="right", fill="y")
        listing.configure(yscrollcommand=scrollbar.set)
        listing.pack(fill="both", expand=True)
        state["shown"] = -1

        # GUI 定时器只绘制新到的图像版本，展示反馈可按曝光戳与板端记录配对。
        def tick():
            for _ in range(4):
                rclpy.spin_once(node, timeout_sec=0)
            if state["jpeg"] and state["shown"] != state["version"]:
                im = Image.open(BytesIO(state["jpeg"]))
                im.thumbnail((1100, 800))
                canvas.photo = ImageTk.PhotoImage(im)
                canvas.configure(image=canvas.photo, text="")
                state["shown"] = state["version"]
                now = time.monotonic()
                if (
                    display_ack is not None
                    and now - state["last_ack"] >= 0.5
                    and now - state.get("clock_received", -1e9) < 0.4
                ):
                    lag = (state["clock_ns"] - state["image_ns"]) * 1e-6
                    if lag >= 0:
                        state["display_sim_ms"] = round(lag, 2)
                        display_ack.publish(
                            String(
                                data=json.dumps(
                                    {
                                        "stamp_ns": state["image_ns"],
                                        "frame_id": state["image_frame"],
                                        "sim_header_to_tk_submit_ms": round(lag, 2),
                                    }
                                )
                            )
                        )
                        state["last_ack"] = now
            f = state["result"]
            if f:
                age = time.monotonic() - state["arrival"] if state["arrival"] else None
                age_text = f"{age:.1f} s" if age is not None else "等待预览"
                m = f["metrics"]
                lines = [
                    f"{f['backend'].upper()}   {m['inference_ms']} ms",
                    f"检测 FPS   {m['detection_fps']}",
                    f"距上次预览   {age_text}",
                    f"帧时间 (ns)   {f['stamp_ns']}",
                    "",
                    "当前画面 / 类别",
                ]
                for k, v in f["counts"]["visible"].items():
                    lines.append(f"  {k}   {v}")
                if "operating_thresholds" in f:
                    lines.extend(
                        [
                            f"本帧 {len(f['detections'])} 个目标",
                            f"板端收图至结果 {m['local_arrival_to_result_ms']} ms",
                            f"源时间至结果（仿真时钟） {m.get('sim_header_to_result_ms')} ms",
                        ]
                    )
                    if state.get("display_sim_ms") is not None:
                        lines.append(f"相机至此窗口（仿真时钟） {state['display_sim_ms']} ms")
                lines.extend(["", "累计记录 / 类别（含局部轨迹）"])
                lines.extend(f"  {k}   {v}" for k, v in f["counts"]["recorded"].items())
                lines.extend(["", f"地图系   {f['map_frame']}", f"机器人   {f['robot_pose']}"])
                panel.configure(text="\n".join(lines))
            if state["scene_changed"]:
                snap = state["scene"]
                if state["shown_session"] != snap["session"]:
                    listing.delete(*listing.get_children())
                    state["shown_session"] = snap["session"]
                for obj in snap["objects"]:
                    oid = obj["id"]
                    values = (oid, obj["class"], obj["observations"], obj["map_position"] or "—")
                    if listing.exists(oid):
                        listing.item(oid, values=values)
                    else:
                        listing.insert("", "end", iid=oid, values=values)
                state["scene_changed"] = False
            if finished() or not rclpy.ok():
                root.quit()
            else:
                root.after(30, tick)

        root.protocol("WM_DELETE_WINDOW", root.quit)
        tick()
        root.mainloop()
    except (KeyboardInterrupt, ExternalShutdownException):
        pass
    finally:
        if root is not None:
            root.destroy()
        node.destroy_node()
        rclpy.try_shutdown()
