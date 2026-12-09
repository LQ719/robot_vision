"""Versioned collection profiles, session manifests and crash-safe local status files."""

import hashlib
import json
import os
import platform
import re
import subprocess
import tempfile
import time
import uuid
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DEFAULT = ROOT / "config/collection.json"
MODES = ("off", "monitor", "navigation", "full", "diagnostic")
ACTUATION = {"requested", "guarded"}
SENSOR_ROLES = {
    "scan",
    "wheel",
    "imu",
    "joints",
    "tf",
    "tf_static",
    "description",
    "clock",
    "camera",
    "camera_info",
    "camera_compressed",
}
LATCHED = {"tf_static", "description", "map"}


def identifier(value):
    if not isinstance(value, str) or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]{0,95}", value):
        raise ValueError("invalid identifier: " + str(value))
    return value


def read(path):
    return json.loads(Path(path).read_text())


def atomic(path, data):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=".partial-")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, allow_nan=False, indent=2)
            f.write("\n")
        os.replace(tmp, path)
    finally:
        Path(tmp).unlink(missing_ok=True)


def digest(path):
    sha = hashlib.sha256()
    with Path(path).open("rb") as f:
        for part in iter(lambda: f.read(1024 * 1024), b""):
            sha.update(part)
    return sha.hexdigest()


def config(path, environment, mode, control_topics=False):
    cfg = read(path)
    profile = cfg["profiles"][environment]
    topics = {}
    all_names = set()
    for role, definition in cfg["topics"].items():
        name = profile.get("names", {}).get(role, definition["name"])
        if name is None:
            continue
        if not re.fullmatch(r"(?:/[A-Za-z_][A-Za-z0-9_]*)+", name) or name in all_names:
            raise ValueError("invalid or duplicate topic: " + name)
        all_names.add(name)
        if MODES.index(definition["mode"]) <= MODES.index(mode) and (
            control_topics or role not in ACTUATION
        ):
            topics[role] = dict(definition, name=name)
    b = cfg["budgets"].copy()
    if any(not isinstance(v, (float, int)) or not 0 < v <= 1048576 for v in b.values()):
        raise ValueError("invalid collection budget")
    if not 0 < b["cpu_low_pct"] < b["cpu_high_pct"] <= 100:
        raise ValueError("invalid CPU hysteresis")
    return dict(
        topics=topics,
        budgets=b,
        environment=environment,
        mode=mode,
        clock_domain=profile["clock_domain"],
        base_frame=profile["base_frame"],
        source_clocks=profile.get("source_clocks", {}),
        laser=cfg["laser"],
        fault_window=cfg.get("fault_window", {"pre": 60, "post": 30}),
        control_topics=control_topics,
    )


def create(args, cfg):
    robot = identifier(args.robot)
    sid = identifier(args.session or uuid.uuid4().hex)
    folder = Path(args.root).resolve() / robot / sid
    folder.mkdir(parents=True, exist_ok=False)
    info = dict(
        schema=1,
        robot=robot,
        session=sid,
        environment=cfg["environment"],
        mode=cfg["mode"],
        state="starting",
        started_ns=time.time_ns(),
        host=platform.node(),
        kernel=platform.release(),
        distro=os.getenv("ROS_DISTRO"),
        dds_domain=int(os.getenv("ROS_DOMAIN_ID", "0")),
        rmw=os.getenv("RMW_IMPLEMENTATION"),
        scene=args.scene,
        batch=args.batch,
        expert=args.expert,
        storage=args.storage,
        clock_domain=cfg["clock_domain"],
        base_frame=cfg["base_frame"],
        source_time="message header or controller field; absent for Twist",
        bag_time="PC receive CLOCK_REALTIME ns",
        monotonic_time="PC monotonic ns, separate from robot",
        labels=args.labels,
        configuration="configuration/profile.json",
    )
    git = subprocess.run(
        ["git", "-C", str(ROOT), "describe", "--always", "--dirty", "--abbrev=12"],
        capture_output=True,
        text=True,
    )
    info["git"] = git.stdout.strip() or None
    info["software"] = {"python": platform.python_version()}
    try:
        from ament_index_python.packages import get_package_share_directory, PackageNotFoundError
        from xml.etree.ElementTree import parse

        for pkg in ("rclpy", "rosbag2_py", "rosbag2_storage", "autonomous_exploration"):
            try:
                info["software"][pkg] = parse(
                    Path(get_package_share_directory(pkg)) / "package.xml"
                ).findtext("version")
            except (OSError, PackageNotFoundError):
                continue
    except ImportError:
        pass
    if getattr(args, "telemetry_db", None):
        info["telemetry"] = dict(
            path=str(args.telemetry_db.resolve()), session=identifier(args.telemetry_session or sid)
        )
    if getattr(args, "replay_source", None):
        from .replay import source_id

        info["replay_source"] = source_id(args.replay_source)
    from .archive import clock_status

    info["clock_check"] = clock_status()
    atomic(folder / "configuration/profile.json", cfg)
    atomic(folder / "manifest.json", info)
    return folder, info


def catalog(root):
    result = []
    for p in sorted(Path(root).glob("*/*/manifest.json"), key=lambda p: p.stat().st_mtime, reverse=True):
        try:
            m = read(p)
            if p.parent.name != m["session"] or p.parent.parent.name != m["robot"]:
                continue
            if m.get("state") in ("starting", "recording") and (p.parent / "writer.lock").is_file():
                import fcntl

                with (p.parent / "writer.lock").open() as lock:
                    try:
                        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
                    except BlockingIOError:
                        pass
                    else:
                        m.update(state="interrupted", reason="writer process exited before finalization")
            status = p.parent / "recording.json"
            if status.is_file():
                m["recording"] = read(status)
            m["episodes"] = [f.stem for f in sorted((p.parent / "episodes").glob("*.json"))]
            result.append(m)
        except (OSError, ValueError, KeyError):
            continue
    return result
