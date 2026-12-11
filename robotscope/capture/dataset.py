"""Offline native bag -> bounded, grouped NPZ shards; all matching stays within a clock epoch."""

import collections
import json
import math
import sqlite3
import tempfile
from pathlib import Path
from contextlib import closing
import numpy as np
import yaml
from .bags import messages
from .session import atomic, digest, identifier, read

ROLES = {
    "decision",
    "decision_scan",
    "requested",
    "guarded",
    "contact",
    "guard_status",
    "scan",
    "wheel",
    "fused",
    "goal",
    "tf_static",
    "status",
}
TERMINAL = {
    "COMPLETED": "success",
    "INCOMPLETE": "failure",
    "ERROR": "failure",
    "EMERGENCY_STOP": "failure",
    "STOPPED": "aborted",
}


def ns(stamp):
    return stamp.sec * 10**9 + stamp.nanosec


def yaw(q):
    norm = q.x * q.x + q.y * q.y + q.z * q.z + q.w * q.w
    if not math.isfinite(norm) or abs(norm - 1) > 0.05:
        raise ValueError("invalid quaternion")
    return math.atan2(2 * (q.w * q.z + q.x * q.y), 1 - 2 * (q.y * q.y + q.z * q.z))


def unpack(role, msg):
    if role == "contact":
        if type(msg.data) is not bool:
            raise ValueError("contact requires a Boolean physical observation")
        return {"contact": msg.data}
    if role == "guard_status":
        d = json.loads(msg.data)
        if (
            not isinstance(d, dict)
            or type(d.get("intervened")) is not bool
            or type(d.get("seq")) is not int
            or type(d.get("source_ns")) is not int
            or not isinstance(d.get("reason"), str)
        ):
            raise ValueError("guard status needs a decision identity and explicit intervention state")
        identifier(d.get("episode"))
        return d
    if role in ("decision", "decision_scan"):
        d = json.loads(msg.data)
        if not isinstance(d, dict):
            raise ValueError("invalid decision payload")
        identifier(d.get("episode"))
        keys = ("scan_ns", "seq", "source_ns") if role == "decision" else ("scan_ns",)
        if not all(type(d.get(k)) is int and 0 <= d[k] < 2**63 for k in keys):
            raise ValueError("invalid decision identity")
        return d
    if role == "status":
        d = yaml.safe_load(msg.data) or {}
        return {
            k: d.get(k)
            for k in ("state", "reason", "last_error", "decision_episode", "distance_m", "home_error_m")
        }
    if role in ("requested", "guarded"):
        return dict(v=[msg.linear.x, msg.angular.z])
    if role == "tf_static":
        return dict(
            edges=[
                [
                    x.header.frame_id,
                    x.child_frame_id,
                    yaw(x.transform.rotation),
                    x.transform.rotation.x,
                    x.transform.rotation.y,
                ]
                for x in msg.transforms
            ]
        )
    val = dict(src=ns(msg.header.stamp), frame=msg.header.frame_id)
    if role == "scan":
        val.update(
            ranges=list(msg.ranges),
            lo=msg.range_min,
            hi=msg.range_max,
            angle=msg.angle_min,
            step=msg.angle_increment,
        )
    elif role == "goal":
        val["xy"] = [msg.pose.position.x, msg.pose.position.y]
    else:
        p = msg.pose.pose
        v = msg.twist.twist
        val.update(
            pose=[p.position.x, p.position.y, yaw(p.orientation)],
            v=[v.linear.x, v.angular.z],
            child=msg.child_frame_id,
        )
    return val


def index(con, folder, cfg):
    from rclpy.serialization import deserialize_message
    from rosidl_runtime_py.utilities import get_message

    by_name = {v["name"]: (k, get_message(v["type"])) for k, v in cfg["topics"].items() if k in ROLES}
    con.execute(
        "CREATE TABLE obs(role,epoch,src INTEGER,rx INTEGER,mono INTEGER,clock INTEGER,episode TEXT,data TEXT)"
    )
    con.execute("CREATE TABLE live(role,episode,step INTEGER,payload,PRIMARY KEY(role,episode,step))")
    bad = collections.Counter()
    with closing(
        sqlite3.connect((folder / "arrival.sqlite").resolve().as_uri() + "?mode=ro", uri=True)
    ) as arrivals:
        for name, raw, recv in messages(folder / "sensor_bag", set(by_name)):
            role, typ = by_name[name]
            timing = arrivals.execute(
                "SELECT mono_ns,clock_ns,epoch FROM arrivals WHERE topic=? AND rx_ns=?", (name, recv)
            ).fetchall()
            if len(timing) != 1:
                bad["ambiguous_or_missing_arrival"] += 1
                continue
            mono, clock, epoch = timing[0]
            try:
                d = unpack(role, deserialize_message(raw, typ))
            except (TypeError, ValueError, AttributeError, yaml.YAMLError):
                bad["decode_" + role] += 1
                continue
            src = d.get("src", d.get("source_ns", d.get("scan_ns")))
            if role in ("decision", "decision_scan"):
                con.execute(
                    "INSERT OR IGNORE INTO live VALUES(?,?,?,?)",
                    (role, d.get("episode"), d.get("seq", d.get("scan_ns")), msg_hash(d)),
                )
            con.execute(
                "INSERT INTO obs VALUES(?,?,?,?,?,?,?,?)",
                (
                    role,
                    epoch,
                    src,
                    recv,
                    mono,
                    clock,
                    d.get("episode", d.get("decision_episode")),
                    json.dumps(d, separators=(",", ":")),
                ),
            )
    con.execute("CREATE INDEX source_match ON obs(role,epoch,src,episode)")
    con.execute("CREATE INDEX rx_match ON obs(role,epoch,rx)")
    con.execute("CREATE INDEX mono_match ON obs(role,epoch,mono)")
    side = folder / "telemetry/backfill.sqlite"
    if side.is_file():
        with closing(sqlite3.connect(side.resolve().as_uri() + "?mode=ro", uri=True)) as archived:
            for role, raw, board_rx in archived.execute(
                "SELECT stream,data,board_rx_ns FROM records WHERE stream IN ('decision','decision_scan') ORDER BY seq"
            ):
                try:
                    d = json.loads(raw)
                    ep = identifier(d["episode"])
                    scan = d["scan_ns"]
                    k = d.get("seq", scan)
                    prev = con.execute(
                        "SELECT payload FROM live WHERE role=? AND episode=? AND step=?", (role, ep, k)
                    ).fetchone()
                    if prev:
                        bad[
                            "backfill_duplicate" if msg_hash(d) == prev[0] else "backfill_conflict"
                        ] += 1
                        continue
                    epochs = con.execute(
                        "SELECT DISTINCT epoch FROM obs WHERE role='scan' AND src=? LIMIT 2", (scan,)
                    ).fetchall()
                    if len(epochs) != 1:
                        bad["backfill_without_unique_raw_scan_epoch"] += 1
                        continue
                    con.execute("INSERT INTO live VALUES(?,?,?,?)", (role, ep, k, msg_hash(d)))
                    d["board_backfill_rx_ns"] = board_rx
                    con.execute(
                        "INSERT INTO obs VALUES(?,?,?,?,?,?,?,?)",
                        (role, epochs[0][0], d.get("source_ns", scan), -1, -1, None, ep, json.dumps(d)),
                    )
                    bad["backfill_recovered"] += 1
                except (ValueError, KeyError, TypeError):
                    bad["invalid_backfill"] += 1
    con.commit()
    return dict(bad)


def msg_hash(d):
    import hashlib

    return hashlib.sha256(json.dumps(d, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def match(con, role, epoch, key, at, *, future=False, exact=False, episode=None):
    # SQL identifiers are internal constants; timestamp and episode are parameters.
    assert key in ("src", "rx", "mono")
    op = "=" if exact else ">=" if future else "<="
    sql = f"SELECT {key},data FROM obs WHERE role=? AND epoch=? AND {key}{op}?"
    params = [role, epoch, at]
    if episode is not None:
        sql += " AND episode=?"
        params.append(episode)
    pairs = con.execute(
        sql + f" ORDER BY {key} " + ("ASC" if future else "DESC") + " LIMIT 2", params
    ).fetchall()
    if not pairs or (len(pairs) == 2 and pairs[0][0] == pairs[1][0]):
        return None, None
    return json.loads(pairs[0][1]), abs(at - pairs[0][0])


def split_groups(manifests):
    parents = list(range(len(manifests)))

    def find(i):
        while parents[i] != i:
            parents[i] = parents[parents[i]]
            i = parents[i]
        return i

    seen = {}
    for i, m in enumerate(manifests):
        for key in ("scene", "batch"):
            v = (key, m.get(key) or "(unassigned)")
            if v in seen:
                parents[find(i)] = find(seen[v])
            seen[v] = i
    groups = collections.defaultdict(list)
    for i in range(len(parents)):
        groups[find(i)].append(i)
    groups = sorted(
        groups.values(), key=lambda g: min((manifests[i]["robot"], manifests[i]["session"]) for i in g)
    )
    out = {}
    for j, g in enumerate(groups):
        split = (
            "train"
            if j == 0 or len(groups) < 3
            else "validation"
            if j % 10 == 1
            else "test"
            if j % 10 == 2
            else "train"
        )
        for i in g:
            out[i] = split
    return out


def laser_bins(scan, rotation, clip):
    values = np.zeros(360, dtype=np.float32)
    mask = np.zeros(360, dtype=np.uint8)
    if (
        not all(math.isfinite(scan[k]) for k in ("angle", "step", "lo", "hi"))
        or scan["step"] == 0
        or scan["hi"] <= scan["lo"]
    ):
        return values, mask
    for i, r in enumerate(scan["ranges"]):
        if math.isnan(r) or r < scan["lo"] or r == float("-inf") or math.isfinite(r) and r > scan["hi"]:
            continue
        kind = 1 if math.isinf(r) else 2
        val = min(scan["hi"], r, clip)
        j = (
            math.floor((scan["angle"] + i * scan["step"] + rotation + math.pi) * 180 / math.pi + 0.5)
            % 360
        )
        if not mask[j] or val < values[j] or val == values[j] and kind == 2:
            values[j] = val
            mask[j] = kind
    return values, mask


def rotation(con, epoch, mono, base, laser):
    if base == laser:
        return 0.0
    # Static TF trees may arrive in several messages/publishers. Reject tilted planar sensors.
    edges = {}
    for (data,) in con.execute(
        "SELECT data FROM obs WHERE role='tf_static' AND epoch=? AND mono<=? ORDER BY mono",
        (epoch, mono),
    ):
        for parent, child, angle, qx, qy in json.loads(data)["edges"]:
            edges[child] = (parent, angle, abs(qx) + abs(qy) < 1e-3)
    seen = set()
    result = 0.0
    frame = laser
    while frame != base:
        if frame in seen or frame not in edges:
            return None
        seen.add(frame)
        frame, ang, planar = edges[frame]
        if not planar:
            return None
        result += ang
    return result


def aligned(con, role, epoch, key, at, limit, future=False):
    row, delta = match(con, role, epoch, key, at, future=future)
    return (row, delta) if delta is not None and delta <= limit else (None, delta)


def make_step(con, spec, epoch, rx, mono, clock_ns, d, method, episode, cfg):
    limit = int(spec["max_age_s"] * 1e9)
    errors = []
    pose = goal = carrot = velocity = action = None
    values = np.zeros(360)
    mask = np.zeros(360, dtype=np.uint8)
    source = -1
    scan_ns = -1
    scan_age = odom_age = -1
    period = work = np.nan
    braking = False
    internal_reason = "unobserved"
    pose_frame = scan_frame = ""
    goal_age = None
    clock_uncertainty = -1
    min_hit = np.nan
    seq = d.get("seq", -1)
    if method == "controller":
        source = d["source_ns"]
        scan_ns = d["scan_ns"]
        raw, _ = match(con, "scan", epoch, "src", scan_ns, exact=True)
        pose_frame = d["frame"]
        scan_frame = raw["frame"] if raw else ""
        feature, _ = match(con, "decision_scan", epoch, "src", scan_ns, exact=True, episode=episode)
        if raw is None:
            errors.append("raw_scan_missing_or_ambiguous")
        if feature is None:
            errors.append("controller_scan_missing_or_ambiguous")
        else:
            values = np.asarray(feature["ranges"], dtype=float)
            mask = np.asarray([int(s) for s in feature["mask"]], dtype=np.uint8)
            if (
                values.shape != (360,)
                or mask.shape != (360,)
                or np.any(mask > 2)
                or not np.all(np.isfinite(values))
                or np.any(values < 0)
            ):
                raise ValueError("invalid controller scan")
            min_hit = feature["min_hit_m"] if feature["min_hit_m"] is not None else np.nan
        pose, goal, carrot, velocity, action = (
            d[k] for k in ("pose", "goal", "carrot", "velocity", "requested")
        )
        scan_age = source - int(round(d["scan_mid_s"] * 1e9))
        odom_age = source - int(round(d["odom_s"] * 1e9))
        if not d["active"]:
            errors.append("guidance_inactive")
        if not pose_frame:
            errors.append("missing_pose_frame")
        if d["base_frame"] != cfg["base_frame"]:
            errors.append("base_frame_mismatch")
        if not (0 <= scan_age <= limit and 0 <= odom_age <= limit):
            errors.append("stale_controller_input")
        period = d["period_ms"]
        work = d["work_ms"]
        internal_reason = "clear"
        if d["emergency"]:
            internal_reason = "controller_emergency"
        elif d["internal_braking"]:
            internal_reason = "braking_check_requested_replan"
        elif not np.allclose(d["prelimit"], action, atol=1e-8, rtol=0):
            internal_reason = "braking_speed_limited"
        braking = internal_reason != "clear"
    else:
        action = d["v"]
        scan, scan_age = aligned(con, "scan", epoch, "mono", mono, limit)
        pose_msg, odom_age = aligned(con, "fused", epoch, "mono", mono, limit)
        odom_role = "fused"
        if pose_msg is None:
            pose_msg, odom_age = aligned(con, "wheel", epoch, "mono", mono, limit)
            odom_role = "wheel"
        tgt, goal_age = aligned(con, "goal", epoch, "mono", mono, limit)
        if scan is None or pose_msg is None or tgt is None:
            errors.append("approx_input_missing_or_stale")
        else:
            scan_ns = scan["src"]
            pose_frame = pose_msg["frame"]
            scan_frame = scan["frame"]
            pose = pose_msg["pose"]
            velocity = pose_msg["v"]
            goal = tgt["xy"]
            if tgt["frame"] != pose_msg["frame"] or pose_msg["child"] != cfg["base_frame"]:
                errors.append("frame_mismatch")
            rot = rotation(con, epoch, mono, cfg["base_frame"], scan["frame"])
            if rot is None:
                errors.append("laser_tf_unavailable")
            else:
                values, mask = laser_bins(scan, rot, spec["clip_m"])
            if np.any(mask == 2):
                min_hit = float(np.min(values[mask == 2]))
            if cfg["clock_domain"] == "ros_sim" and (
                clock_ns is None
                or any(not 0 <= clock_ns - s["src"] <= limit for s in (scan, pose_msg, tgt))
            ):
                errors.append("unverified_sim_age")
            if cfg["clock_domain"] != "ros_sim":
                for role, sample in (("scan", scan), (odom_role, pose_msg), ("goal", tgt)):
                    peer = cfg.get("source_clocks", {}).get(role)
                    bound = (0, 0, rx) if peer == "pc" else cfg.get("peer_bounds", {}).get(peer)
                    if bound is None or abs(rx - bound[2]) > 300_000_000_000:
                        errors.append("unverified_source_clock_" + role)
                        continue
                    offset, uncertainty, _ = bound
                    clock_uncertainty = max(clock_uncertainty, uncertainty)
                    age = rx - sample["src"] + offset
                    if age - uncertainty < 0 or age + uncertainty > limit:
                        errors.append("unverified_source_age_" + role)

    def vector(item, n):
        return np.full(n, np.nan) if item is None else np.asarray(item, dtype=float)

    pose, goal, carrot, velocity, action = (
        vector(v, n) for v, n in ((pose, 3), (goal, 2), (carrot, 2), (velocity, 2), (action, 2))
    )
    if not all(np.all(np.isfinite(v)) for v in (pose, goal, velocity, action)):
        errors.append("nonfinite_observation")
    if np.count_nonzero(mask) / 360 < spec["min_coverage"]:
        errors.append("blind_scan")
    delta = goal - pose[:2]
    angle = np.arctan2(delta[1], delta[0]) - pose[2]
    rel = [np.linalg.norm(delta), np.arctan2(np.sin(angle), np.cos(angle))]
    inputs = np.r_[
        np.where(mask > 0, np.clip(values, 0, spec["clip_m"]) / spec["clip_m"], 0),
        min(rel[0] / spec["max_goal_m"], 1),
        rel[1] / np.pi,
        velocity / [spec["linear_scale"], spec["angular_scale"]],
    ].astype(np.float32)
    # A Twist has no decision stamp. Anchor a candidate to the observed request and
    # exclude any output at or after the next request on this PC.
    anchor = mono
    if method == "controller":
        anchor = -1
        if mono >= 0 and math.isfinite(period) and period > 0:
            req, req_delta = aligned(
                con, "requested", epoch, "mono", mono, min(limit, int(period * 1e6))
            )
            if req and np.allclose(req["v"], action, atol=1e-6, rtol=0):
                anchor = mono - req_delta
    guarded = guard_dt = None
    if anchor >= 0:
        _, next_request = match(con, "requested", epoch, "mono", anchor + 1, future=True)
        tolerance = min(limit, next_request) if next_request is not None else limit
        guarded, guard_dt = aligned(con, "guarded", epoch, "mono", anchor, tolerance, future=True)
    wheel, wheel_dt = aligned(
        con, "wheel", epoch, "src" if source >= 0 else "mono", source if source >= 0 else mono, limit
    )
    fused, _ = aligned(
        con, "fused", epoch, "src" if source >= 0 else "mono", source if source >= 0 else mono, limit
    )
    feedback, feedback_dt = (
        aligned(con, "wheel", epoch, "mono", mono, limit, True) if mono >= 0 else (None, None)
    )
    guard = vector(guarded["v"] if guarded else None, 2)
    contact, contact_dt = (
        aligned(con, "contact", epoch, "mono", mono, limit)
        if mono >= 0 and "contact" in cfg.get("topics", {})
        else (None, None)
    )
    guard_evidence = None
    if method == "controller" and "guard_status" in cfg.get("topics", {}):
        report, _ = match(con, "guard_status", epoch, "src", source, exact=True, episode=episode)
        if report and report["seq"] == seq:
            guard_evidence = report
    category = (
        "safety"
        if braking or guard_evidence and guard_evidence["intervened"]
        else "guard_difference"
        if guarded and not np.allclose(guard, action, atol=0.005)
        else "normal"
        if guarded
        else "guard_unknown"
    )
    return dict(
        X=inputs,
        y=action.astype(np.float32),
        laser_mask=mask,
        valid=not errors,
        reason="|".join(errors),
        episode=episode,
        seq=seq,
        rx_ns=rx,
        rx_mono_ns=mono,
        source_ns=source,
        scan_ns=scan_ns,
        clock_epoch=epoch,
        scene_clock_ns=clock_ns if clock_ns is not None else -1,
        method=method,
        pose=pose,
        goal=goal,
        carrot=carrot,
        measured=velocity,
        relative_goal=rel,
        guarded=guard,
        guard_rx_delta_ns=guard_dt if guard_dt is not None else -1,
        wheel_pose=vector(wheel["pose"] if wheel else None, 3),
        fused_pose=vector(fused["pose"] if fused else None, 3),
        next_motion=vector(feedback["v"] if feedback else None, 2),
        feedback_rx_delta_ns=feedback_dt if feedback_dt is not None else -1,
        scan_age_ns=scan_age if scan_age is not None else -1,
        odom_age_ns=odom_age if odom_age is not None else -1,
        internal_braking=braking,
        protection=category,
        prelimit=vector(d.get("prelimit"), 2),
        internal_protection_reason=internal_reason,
        guard_request_mono_ns=anchor,
        guard_intervened="unknown"
        if guard_evidence is None
        else "yes"
        if guard_evidence["intervened"]
        else "no",
        guard_reason=guard_evidence["reason"] if guard_evidence else "",
        collision="unknown" if contact is None else "yes" if contact["contact"] else "no",
        contact_rx_delta_ns=contact_dt if contact_dt is not None else -1,
        min_hit_m=min_hit,
        period_ms=period,
        work_ms=work,
        board_backfill_rx_ns=d.get("board_backfill_rx_ns", -1),
        pose_frame=pose_frame,
        scan_frame=scan_frame,
        base_frame=cfg["base_frame"],
        wheel_frame=wheel["frame"] if wheel else "",
        fused_frame=fused["frame"] if fused else "",
        approx_goal_rx_delta_ns=goal_age if goal_age is not None else -1,
        source_clock_uncertainty_ns=clock_uncertainty,
    )


def export(folders, dest, method="controller", shard=512):
    folders = [Path(p).resolve() for p in folders]
    dest = Path(dest).resolve()
    manifests = [read(f / "manifest.json") for f in folders]
    if not manifests or len({(m["robot"], m["session"]) for m in manifests}) != len(folders):
        raise ValueError("missing or duplicate session")
    if any(m["state"] != "stopped" for m in manifests):
        raise ValueError("stop and verify every recording before export")
    from .bags import verify

    for f in folders:
        if not verify(f, save=False)["ok"]:
            raise ValueError("bag integrity failure: " + str(f))
    if dest.exists():
        raise FileExistsError(dest)
    dest.parent.mkdir(parents=True, exist_ok=True)
    splits = split_groups(manifests)
    summary = dict(
        schema=1,
        method=method,
        inputs=364,
        outputs=2,
        sessions=[],
        rows=0,
        valid=0,
        shards=[],
        rejected={},
    )
    buffers = collections.defaultdict(list)
    with tempfile.TemporaryDirectory(dir=dest.parent) as tmp:
        out = Path(tmp) / "dataset"
        out.mkdir()

        def flush(group):
            rows = buffers.pop(group)
            path = out / group / f"part-{len(summary['shards']):06d}.npz"
            path.parent.mkdir(parents=True, exist_ok=True)
            arrays = {k: np.asarray([r[k] for r in rows]) for k in rows[0]}
            if arrays["X"].shape != (len(rows), summary["inputs"]) or arrays["y"].shape != (
                len(rows),
                summary["outputs"],
            ):
                raise ValueError("decision input/action dimensions differ from dataset contract")
            np.savez_compressed(path, **arrays)
            summary["shards"].append(
                dict(path=str(path.relative_to(out)), rows=len(rows), sha256=digest(path))
            )

        for i, (folder, m) in enumerate(zip(folders, manifests)):
            cfg = read(folder / "configuration/profile.json")
            if method == "approximate" and cfg["clock_domain"] != "ros_sim":
                import datetime

                cfg["peer_bounds"] = {}
                for p in (folder / "configuration/clock_peers").glob("*.json"):
                    c = read(p)
                    if c.get("peer_offset_ns") is not None and c.get("peer_uncertainty_ns") is not None:
                        at = int(datetime.datetime.fromisoformat(c["observed_utc"]).timestamp() * 1e9)
                        cfg["peer_bounds"][c["peer"]] = (
                            c["peer_offset_ns"],
                            c["peer_uncertainty_ns"],
                            at,
                        )
            spec = cfg["laser"]
            if (
                int(spec["bins"]) != 360
                or min(
                    spec[k]
                    for k in ("clip_m", "max_goal_m", "linear_scale", "angular_scale", "max_age_s")
                )
                <= 0
                or not 0 < spec["min_coverage"] <= 1
            ):
                raise ValueError("invalid 364-input laser profile")
            manual = [
                read(p)
                for p in (folder / "episodes").glob("*.json")
                if read(p).get("source") == "operator"
            ]
            stats = {}
            ignored = collections.Counter()
            preview = dict(trajectory=[], laser=[], mask=[], ranges_m=spec["clip_m"])
            preview_stride = 1
            with closing(sqlite3.connect(Path(tmp) / f"index-{i}.db")) as con:
                decode_errors = index(con, folder, cfg)
                final = {}
                for ep, raw in con.execute(
                    "SELECT episode,data FROM obs WHERE role='status' AND episode IS NOT NULL ORDER BY mono"
                ):
                    st = json.loads(raw)
                    if st["state"] in TERMINAL:
                        reason = st.get("last_error") or st.get("reason")
                        final[ep] = (
                            "aborted" if reason == "用户停止任务" else TERMINAL[st["state"]],
                            reason,
                            st.get("distance_m"),
                        )
                role = "decision" if method == "controller" else "requested"
                last = {}
                order = "epoch,src" if method == "controller" else "mono"
                for epoch, rx, mono, clock_ns, raw in con.execute(
                    "SELECT epoch,rx,mono,clock,data FROM obs WHERE role=? ORDER BY " + order, (role,)
                ):
                    d = json.loads(raw)
                    item = next(
                        (
                            e
                            for e in manual
                            if e["start_rx_ns"] <= rx <= e["end_rx_ns"]
                            and e.get("clock_epoch") in (None, epoch)
                        ),
                        None,
                    )
                    ep = d.get("episode") if method == "controller" else item and item["episode"]
                    if not ep:
                        ignored["no_episode"] += 1
                        continue
                    try:
                        identifier(ep)
                        row = make_step(con, spec, epoch, rx, mono, clock_ns, d, method, ep, cfg)
                    except (KeyError, TypeError, ValueError, IndexError, OverflowError):
                        ignored["malformed_decision"] += 1
                        continue
                    outcome, reason, distance = final.get(ep, ("unknown", None, None))
                    if item and item["episode"] == ep:
                        outcome, reason = item["outcome"], item["reason"]
                    row.update(
                        robot=m["robot"],
                        session=m["session"],
                        expert=m.get("expert")
                        or ("autonomous_exploration" if method == "controller" else "unknown"),
                        step_id=row["seq"] if method == "controller" else rx,
                        outcome=outcome,
                        end_reason=reason or "",
                        traveled_m=distance if distance is not None else np.nan,
                    )
                    es = stats.setdefault(
                        ep,
                        dict(
                            episode=ep,
                            session=m["session"],
                            source="controller" if method == "controller" else "operator",
                            start_rx_ns=rx,
                            end_rx_ns=rx,
                            rows=0,
                            valid=0,
                            gaps=0,
                            outcome=outcome,
                            reason=reason,
                        ),
                    )
                    if rx >= 0:
                        if es["start_rx_ns"] < 0:
                            es["start_rx_ns"] = rx
                        es["end_rx_ns"] = max(es["end_rx_ns"], rx)
                    es["rows"] += 1
                    es["valid"] += int(row["valid"])
                    if row["valid"] and es["rows"] % preview_stride == 0:
                        preview["trajectory"].append(row["pose"][:2].tolist())
                        preview.update(
                            laser=row["X"][:360:3].tolist(),
                            mask=row["laser_mask"][::3].tolist(),
                            episode=ep,
                        )
                        if len(preview["trajectory"]) >= 400:
                            preview["trajectory"] = preview["trajectory"][::2]
                            preview_stride *= 2
                    if method == "controller" and ep in last:
                        es["gaps"] += max(0, row["seq"] - last[ep] - 1)
                    last[ep] = row["seq"]
                    category = (
                        "invalid"
                        if not row["valid"]
                        else "failed"
                        if outcome in ("failure", "aborted")
                        else row["protection"]
                    )
                    group = f"{splits[i]}/{category}"
                    if not row["valid"]:
                        for why in row["reason"].split("|"):
                            summary["rejected"][why] = summary["rejected"].get(why, 0) + 1
                    buffers[group].append(row)
                    summary["rows"] += 1
                    summary["valid"] += int(row["valid"])
                    if len(buffers[group]) >= shard:
                        flush(group)
                for ep, e in stats.items():
                    p = folder / "episodes" / (identifier(ep) + ".json")
                    if not p.exists() or read(p).get("source") == "controller":
                        atomic(p, e)
                summary["sessions"].append(
                    dict(
                        robot=m["robot"],
                        session=m["session"],
                        split=splits[i],
                        scene=m["scene"],
                        batch=m["batch"],
                        labels=m["labels"],
                        normalization=spec,
                        episodes=stats,
                        decode_errors=decode_errors,
                        ignored=dict(ignored),
                    )
                )
                atomic(folder / "reports/preview.json", preview)
        for group in list(buffers):
            flush(group)
        summary["usable"] = summary["valid"] > 0
        atomic(out / "dataset.json", summary)
        out.rename(dest)
    for f, s in zip(folders, summary["sessions"]):
        atomic(
            f / "reports/dataset.json",
            dict(
                path=str(dest),
                inputs=summary["inputs"],
                outputs=summary["outputs"],
                laser_bins=s["normalization"]["bins"],
                shape_checked=any(e["rows"] for e in s["episodes"].values()),
                rows=sum(e["rows"] for e in s["episodes"].values()),
                valid=sum(e["valid"] for e in s["episodes"].values()),
                method=method,
            ),
        )
    return summary
