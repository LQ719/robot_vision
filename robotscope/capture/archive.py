"""Index existing robot products without changing the source, or copy a portable snapshot."""

import datetime
import os
import shutil
import subprocess
import tempfile
from pathlib import Path
from .session import atomic, digest, identifier, read

KINDS = (
    "vision",
    "patrol",
    "exploration",
    "calibration",
    "parameters",
    "model",
    "scenario",
    "diagnostics",
)


def attach(folder, kind, source, copy=False):
    folder = Path(folder)
    m = read(folder / "manifest.json")
    src = Path(source).resolve(strict=True)
    if folder.resolve() == src or folder.resolve().is_relative_to(src):
        raise ValueError("recursive source")
    allowed = {
        ".json",
        ".jsonl",
        ".csv",
        ".log",
        ".yaml",
        ".yml",
        ".png",
        ".jpg",
        ".jpeg",
        ".pgm",
        ".bin",
        ".rknn",
        ".onnx",
        ".urdf",
        ".sdf",
        ".xml",
        ".txt",
        ".md",
    }
    files = (
        [src]
        if src.is_file()
        else (p for p in src.rglob("*") if p.is_file() and p.suffix.lower() in allowed)
    )
    base = folder / "artifacts" / kind
    if base.resolve().is_relative_to(src) or src.is_relative_to(base.resolve()):
        raise ValueError("archive source overlaps destination")
    base.mkdir(parents=True, exist_ok=True)
    staging = Path(tempfile.mkdtemp(dir=base, prefix=".partial-"))
    try:
        items = []
        for p in files:
            if p.is_symlink() or not p.resolve().is_relative_to(src if src.is_dir() else src.parent):
                continue
            rel = p.name if src.is_file() else str(p.relative_to(src))
            measured = p
            if copy:
                measured = staging / "files" / rel
                measured.parent.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(p, measured)
            items.append(dict(file=rel, bytes=measured.stat().st_size, sha256=digest(measured)))
        if not items:
            raise ValueError("no supported artifact files")
        index = dict(
            robot=m["robot"],
            session=m["session"],
            kind=kind,
            source=str(src),
            copied=copy,
            files=sorted(items, key=lambda x: x["file"]),
        )
        atomic(staging / "index.json", index)
        key = digest(staging / "index.json")[:20]
        dest = base / key
        try:
            staging.rename(dest)
        except OSError:
            if not dest.is_dir() or read(dest / "index.json") != index:
                raise
        return dict(path=str(dest), count=len(items), kind=kind, portable=copy)
    finally:
        if staging.exists():
            shutil.rmtree(staging)


def episode(folder, eid, start_ns, end_ns, outcome, reason, epoch=None):
    import fcntl

    with (folder / "episodes.lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        return save_episode(folder, eid, start_ns, end_ns, outcome, reason, epoch)


def save_episode(folder, eid, start_ns, end_ns, outcome, reason, epoch):
    m = read(folder / "manifest.json")
    if start_ns < 0 or end_ns <= start_ns:
        raise ValueError("require a positive PC receive-time interval")
    dest = folder / "episodes" / (identifier(eid) + ".json")
    value = dict(
        episode=eid,
        session=m["session"],
        robot=m["robot"],
        start_rx_ns=start_ns,
        end_rx_ns=end_ns,
        outcome=outcome,
        reason=reason,
        clock_epoch=epoch,
        source="operator",
    )
    if dest.exists() and read(dest) != value:
        raise ValueError("episode already exists with different evidence")
    for p in dest.parent.glob("*.json"):
        other = read(p)
        if (
            p != dest
            and other.get("source") == "operator"
            and start_ns <= other["end_rx_ns"]
            and end_ns >= other["start_rx_ns"]
        ):
            raise ValueError("overlapping episodes")
    atomic(dest, value)
    return value


def clock_status(peer=None):
    """Host-only measurement. A remote time offset needs an independently measured bound."""
    cmd = ["timedatectl", "show", "--property=NTPSynchronized", "--value"]
    try:
        result = subprocess.run(cmd, capture_output=True, text=True, timeout=2)
        ntp = result.stdout.strip() if result.returncode == 0 else None
    except (OSError, subprocess.TimeoutExpired):
        ntp = None
    result = dict(
        host=os.uname().nodename,
        observed_utc=datetime.datetime.now(datetime.timezone.utc).isoformat(),
        ntp_synchronized={"yes": True, "no": False}.get(ntp),
        peer_offset_ns=None,
        peer_uncertainty_ns=None,
    )
    if peer:
        import re, time

        if not re.fullmatch(r"[a-zA-Z0-9_][\w.@:-]*", peer):
            raise ValueError("invalid SSH host")
        best = None
        for _ in range(3):
            start = time.time_ns()
            mono = time.monotonic_ns()
            try:
                p = subprocess.run(
                    ["ssh", "-oBatchMode=yes", "-oConnectTimeout=3", peer, "date +%s%N"],
                    capture_output=True,
                    text=True,
                    timeout=8,
                )
            except (OSError, subprocess.TimeoutExpired):
                continue
            end = time.time_ns()
            elapsed = time.monotonic_ns() - mono
            if p.returncode or not p.stdout.strip().isdigit() or abs(end - start - elapsed) > 1000000:
                continue
            measurement = (elapsed, int(p.stdout.strip()) - (start + end) // 2)
            if best is None or measurement[0] < best[0]:
                best = measurement
        result["peer"] = peer
        if best:
            result.update(
                peer_offset_ns=best[1],
                peer_uncertainty_ns=best[0] // 2 + 1000000,
                method="SSH wall-clock midpoint; minimum of three observed round trips",
            )
    return result


def compress(folder):
    """Native Humble file/zstd conversion. Keep the verified source bag until separately archived."""
    import rosbag2_py as bag
    import yaml
    from .bags import messages, metadata, verify

    folder = Path(folder)
    report = verify(folder)
    if not report["ok"] or not report["total"]:
        raise ValueError("source bag is empty or inconsistent")
    available = shutil.disk_usage(folder).free
    size = sum(x["bytes"] for x in report["files"])
    reserve = read(folder / "configuration/profile.json")["budgets"]["free_mib"] * 1048576
    if available < size * 2 + reserve:
        raise OSError("insufficient temporary disk space for conversion")
    dest = folder / "artifacts" / "sensor_bag_zstd"
    dest.parent.mkdir(exist_ok=True)
    src = folder / "sensor_bag"
    if dest.exists():
        raise FileExistsError(dest)
    with tempfile.TemporaryDirectory(dir=dest.parent) as tmp:
        temp = Path(tmp)
        out = temp / "bag"
        opts = temp / "options.yaml"
        opts.write_text(
            yaml.safe_dump(
                dict(
                    output_bags=[
                        dict(
                            uri=str(out.resolve()),
                            all=True,
                            storage_id=metadata(src)["storage_identifier"],
                            compression_mode="file",
                            compression_format="zstd",
                            compression_threads=1,
                            compression_queue_size=1,
                        )
                    ]
                )
            )
        )
        bag.bag_rewrite([bag.StorageOptions(uri=str(src.resolve()))], str(opts))
        import hashlib

        def fingerprint(path):
            h = hashlib.sha256()
            count = 0
            for topic, raw, ns in messages(path):
                h.update(
                    topic.encode() + b"\0" + ns.to_bytes(8, "big") + len(raw).to_bytes(8, "big") + raw
                )
                count += 1
            return count, h.hexdigest()

        source = fingerprint(src)
        if fingerprint(out) != source:
            raise ValueError("compressed bag differs from source")
        out.rename(dest)
    return dict(path=str(dest), messages=source[0], content_sha256=source[1])
