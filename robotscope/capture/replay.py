"""Play only explicit historical sensors on localhost in an independent DDS domain."""

import math
import os
import signal
import subprocess
import sys
import time
from .bags import metadata, messages
from .session import DEFAULT, ROOT, SENSOR_ROLES, identifier, read

INPUTS = {
    "navigation": {"clock", "description", "scan", "wheel", "imu", "joints", "tf", "tf_static"},
    "vision": {"clock", "camera", "camera_info", "camera_compressed", "tf", "tf_static"},
}


def isolated(domain, live, recorded):
    if not 1 <= domain <= 232 or domain in (int(live), int(recorded)):
        raise ValueError("choose a separate unused DDS domain (1..232)")
    env = dict(os.environ)
    for k in (
        "ROS_DISCOVERY_SERVER",
        "FASTRTPS_DEFAULT_PROFILES_FILE",
        "FASTDDS_DEFAULT_PROFILES_FILE",
        "CYCLONEDDS_URI",
        "ROS_STATIC_PEERS",
        "ROS_AUTOMATIC_DISCOVERY_RANGE",
        "RMW_FASTRTPS_USE_QOS_FROM_XML",
    ):
        env.pop(k, None)
    env.update(
        ROS_DOMAIN_ID=str(domain),
        ROS_LOCALHOST_ONLY="1",
        RMW_IMPLEMENTATION="rmw_fastrtps_cpp",
        SKIP_DEFAULT_XML="1",
    )
    return env


def selected(folder, kind, roles):
    profile = read(folder / "configuration/profile.json")["topics"]
    known = read(DEFAULT)["topics"]
    recorded = {
        x["topic_metadata"]["name"]: x
        for x in metadata(folder / "sensor_bag")["topics_with_message_count"]
        if x["message_count"]
    }
    allowed = INPUTS[kind]
    if roles and not set(roles) <= allowed:
        raise ValueError("role is outside this replay input whitelist")
    out = {}
    for role in roles or sorted(allowed - {"tf"}):
        t = profile.get(role)
        if not t or t["name"] not in recorded:
            if roles:
                raise ValueError("requested input is missing: " + role)
            continue
        name = t["name"]
        actual = recorded[name]["topic_metadata"]["type"]
        if (
            role not in SENSOR_ROLES
            or actual != known[role]["type"]
            or actual != t["type"]
            or any(s in name.lower() for s in ("cmd_vel", "motor", "actuator", "trajectory_controller"))
        ):
            raise ValueError("unsafe or unexpected replay mapping: " + role)
        out[role] = (name, actual)
    if not out:
        raise ValueError("no recorded inputs for " + kind)
    return out


def start(opts):
    folder = opts.folder.resolve()
    manifest = read(folder / "manifest.json")
    if manifest["state"] != "stopped" or not read(folder / "reports/integrity.json")["ok"]:
        raise ValueError("closed verified bag required")
    source_id(folder)
    env = isolated(opts.domain, os.getenv("ROS_DOMAIN_ID", "0"), manifest["dds_domain"])
    env["ROBOTSCOPE_REPLAY_LIVE_DOMAIN"] = os.getenv("ROS_DOMAIN_ID", "0")
    # Only this child joins the private graph. The invoking shell and any live robot keep their settings.
    args = [
        sys.executable,
        str(ROOT / "scripts/collection.py"),
        "_play",
        str(folder),
        "--kind",
        opts.kind,
        "--rate",
        str(opts.rate),
        "--offset",
        str(opts.offset),
    ]
    for role in opts.role or []:
        args += ["--role", role]
    if opts.fault:
        args += ["--fault", identifier(opts.fault)]
    if opts.paused:
        args += ["--paused"]
    os.execve(sys.executable, args, env)


def play(opts):
    import rclpy
    from rclpy.qos import QoSProfile, DurabilityPolicy, ReliabilityPolicy
    from rosidl_runtime_py.utilities import get_message

    if (
        os.getenv("ROS_LOCALHOST_ONLY") != "1"
        or os.getenv("SKIP_DEFAULT_XML") != "1"
        or os.getenv("ROBOTSCOPE_REPLAY_LIVE_DOMAIN") in (None, os.getenv("ROS_DOMAIN_ID"))
    ):
        raise ValueError("use collection replay")
    folder = opts.folder
    manifest = read(folder / "manifest.json")
    if int(os.environ["ROS_DOMAIN_ID"]) == manifest["dds_domain"]:
        raise ValueError("recording domain is active")
    inputs = selected(folder, opts.kind, opts.role)
    meta = metadata(folder / "sensor_bag")
    start_ns = meta["starting_time"]["nanoseconds_since_epoch"]
    if opts.fault:
        fault = read(folder / "diagnostics" / (identifier(opts.fault) + ".json"))
        opts.offset = max(0, (fault["at_rx_ns"] - start_ns) / 1e9 - fault["requested_pre_s"])
    if (
        not math.isfinite(opts.rate)
        or opts.rate <= 0
        or not math.isfinite(opts.offset)
        or not 0 <= opts.offset <= meta["duration"]["nanoseconds"] / 1e9
    ):
        raise ValueError("invalid rate or offset")
    rclpy.init()
    node = rclpy.create_node(
        "robotscope_replay_guard", enable_rosout=False, start_parameter_services=False
    )
    proc = None
    stop = False

    def stopping(*_):
        nonlocal stop
        stop = True

    def graph():
        names = [n for n, _ in node.get_node_names_and_namespaces()]
        if any(
            any(
                k in n.lower()
                for k in (
                    "sim_bridge",
                    "control_guard",
                    "motor",
                    "actuator",
                    "ros2_control",
                    "controller_manager",
                    "patrol_motion",
                )
            )
            for n in names
        ):
            raise RuntimeError("actuator or bridge in replay domain")
        return names

    try:
        for _ in range(8):
            rclpy.spin_once(node, timeout_sec=0.05)
        if "rosbag2_player" in graph():
            raise RuntimeError("replay domain already has a player")
        # Seed retained inputs for an offset replay. Keep these publishers alive until the player exits.
        if opts.offset:
            retained = {n: t for k, (n, t) in inputs.items() if k in ("tf_static", "description")}
            primed = {}
            transforms = {}
            from rclpy.serialization import deserialize_message
            from tf2_msgs.msg import TFMessage

            for n, raw, rx in messages(folder / "sensor_bag", set(retained)):
                if rx > start_ns + int(opts.offset * 1e9):
                    break
                if retained[n] == "tf2_msgs/msg/TFMessage":
                    for t in deserialize_message(raw, TFMessage).transforms:
                        transforms[t.child_frame_id] = t
                    primed[n] = TFMessage(transforms=list(transforms.values()))
                else:
                    primed[n] = raw
            qos = QoSProfile(
                depth=1,
                durability=DurabilityPolicy.TRANSIENT_LOCAL,
                reliability=ReliabilityPolicy.RELIABLE,
            )
            for n, msg in primed.items():
                node.create_publisher(get_message(retained[n]), n, qos).publish(msg)
        command = [
            "ros2",
            "bag",
            "play",
            str(folder / "sensor_bag"),
            "--rate",
            str(opts.rate),
            "--start-offset",
            str(opts.offset),
            "--topics",
            *[n for n, _ in inputs.values()],
        ]
        if opts.paused:
            command += ["--start-paused"]
        if not sys.stdin.isatty():
            command += ["--disable-keyboard-controls"]
        for s in (signal.SIGTERM, signal.SIGINT):
            signal.signal(s, stopping)
        print(
            "localhost domain",
            os.environ["ROS_DOMAIN_ID"],
            "sensor inputs",
            [v[0] for v in inputs.values()],
            flush=True,
        )
        proc = subprocess.Popen(command)
        while proc.poll() is None and not stop:
            graph()
            time.sleep(0.15)
        return dict(
            domain=int(os.environ["ROS_DOMAIN_ID"]), inputs=list(inputs), ok=stop or proc.returncode == 0
        )
    finally:
        if proc and proc.poll() is None:
            proc.send_signal(signal.SIGINT)
            try:
                proc.wait(5)
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.wait()
        node.destroy_node()
        rclpy.try_shutdown()


def compare(a, b):
    from rclpy.serialization import deserialize_message
    from std_msgs.msg import String
    import json

    def actions(folder):
        cfg = read(folder / "configuration/profile.json")
        t = cfg["topics"].get("decision")
        by_stamp = {}
        ambiguous = set()
        if not t:
            return by_stamp
        for _, raw, _ in messages(folder / "sensor_bag", {t["name"]}):
            d = json.loads(deserialize_message(raw, String).data)
            k = d["scan_ns"], d["source_ns"]
            if k in by_stamp:
                ambiguous.add(k)
            by_stamp[k] = d["requested"]
        return {k: v for k, v in by_stamp.items() if k not in ambiguous}

    rows = [read(p / "manifest.json") for p in (a, b)]
    if not rows[0].get("replay_source") or rows[0]["replay_source"]["sha256"] != rows[1].get(
        "replay_source", {}
    ).get("sha256"):
        raise ValueError("matching recorded --replay-source required")
    aa, bb = actions(a), actions(b)
    keys = aa.keys() & bb.keys()
    return dict(
        source=rows[0]["replay_source"],
        runs=[
            dict(git=m["git"], session=m["session"], topics=read(p / "reports/integrity.json")["topics"])
            for m, p in zip(rows, (a, b))
        ],
        exact_decisions_matched=len(keys),
        unmatched=[len(aa) - len(keys), len(bb) - len(keys)],
        mean_absolute_action_difference=[
            sum(abs(aa[k][i] - bb[k][i]) for k in keys) / len(keys) for i in (0, 1)
        ]
        if keys
        else None,
    )


def source_id(folder):
    import hashlib
    from .session import digest

    m = read(folder / "manifest.json")
    report = read(folder / "reports/integrity.json")
    if not report["ok"] or not report["total"]:
        raise ValueError("source needs a verified bag")
    h = hashlib.sha256()
    for f in report["files"]:
        path = (folder / "sensor_bag" / f["name"]).resolve()
        if not path.is_file() or path.parent != (folder / "sensor_bag").resolve():
            raise ValueError("invalid source segment")
        sha = digest(path)
        if sha != f["sha256"]:
            raise ValueError("source segment has changed")
        h.update(bytes.fromhex(sha))
    return dict(robot=m["robot"], session=m["session"], sha256=h.hexdigest())


def control(opts):
    import json

    if not math.isfinite(opts.rate) or opts.rate <= 0:
        raise ValueError("positive playback rate required")
    env = isolated(
        opts.domain, os.getenv("ROS_DOMAIN_ID", "0"), read(opts.folder / "manifest.json")["dds_domain"]
    )
    srv = {"pause": "Pause", "resume": "Resume", "rate": "SetRate"}[opts.action]
    name = "set_rate" if opts.action == "rate" else opts.action
    req = {"rate": opts.rate} if opts.action == "rate" else {}
    proc = subprocess.run(
        [
            "ros2",
            "service",
            "call",
            "/rosbag2_player/" + name,
            "rosbag2_interfaces/srv/" + srv,
            json.dumps(req),
        ],
        env=env,
        timeout=8,
    )
    return dict(ok=proc.returncode == 0, domain=opts.domain, action=opts.action)
