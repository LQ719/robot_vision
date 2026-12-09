"""Read native rosbag2 storage and verify every segment against the Humble metadata."""

from pathlib import Path
import sqlite3
from contextlib import closing
import yaml
from .session import atomic, digest, read


def metadata(path):
    return yaml.safe_load((Path(path) / "metadata.yaml").read_text())["rosbag2_bagfile_information"]


def messages(path, topics=None):
    import rosbag2_py as bag

    meta = metadata(path)
    compressed = bool(meta.get("compression_format"))
    reader = bag.SequentialCompressionReader() if compressed else bag.SequentialReader()
    reader.open(
        bag.StorageOptions(uri=str(path), storage_id=meta["storage_identifier"]),
        bag.ConverterOptions("", ""),
    )
    if topics is not None:
        if not topics:
            return
        reader.set_filter(bag.StorageFilter(topics=list(topics)))
    while reader.has_next():
        yield reader.read_next()


def verify(folder, save=True):
    folder = Path(folder)
    path = folder / "sensor_bag"
    m = metadata(path)
    stats = {}
    files = []
    errors = []
    for rel in m["relative_file_paths"]:
        f = (path / rel).resolve()
        if f.parent != path.resolve() or not f.is_file():
            raise ValueError("invalid bag segment: " + str(rel))
        if f.suffix == ".db3":
            with closing(sqlite3.connect(f.as_uri() + "?mode=ro", uri=True)) as con:
                if con.execute("pragma quick_check").fetchone()[0] != "ok":
                    errors.append(str(rel) + " sqlite integrity")
        files.append(dict(name=rel, bytes=f.stat().st_size, sha256=digest(f)))
    for name, raw, ns in messages(path):
        s = stats.setdefault(name, dict(count=0, first_ns=ns, last_ns=ns, bytes=0))
        s["count"] += 1
        s["first_ns"] = min(ns, s["first_ns"])
        s["last_ns"] = max(ns, s["last_ns"])
        s["bytes"] += len(raw)
    expected = {x["topic_metadata"]["name"]: x["message_count"] for x in m["topics_with_message_count"]}
    if (
        any(stats.get(n, {}).get("count", 0) != v for n, v in expected.items())
        or sum(s["count"] for s in stats.values()) != m["message_count"]
    ):
        errors.append("bag count disagrees with metadata")
    baseline = folder / "reports/integrity.json"
    old = read(baseline) if baseline.is_file() else None
    if (
        old
        and old.get("ok")
        and [(f["name"], f["sha256"]) for f in files] != [(f["name"], f["sha256"]) for f in old["files"]]
    ):
        errors.append("segment digest differs from sealed baseline")
    arrivals = folder / "arrival.sqlite"
    if not arrivals.is_file():
        errors.append("missing arrival index")
    else:
        with closing(sqlite3.connect(arrivals.resolve().as_uri() + "?mode=ro", uri=True)) as con:
            if con.execute("pragma quick_check").fetchone()[0] != "ok":
                errors.append("arrival index integrity")
            counts = dict(con.execute("SELECT topic,count(*) FROM arrivals GROUP BY topic"))
            if counts != {k: v["count"] for k, v in stats.items()}:
                errors.append("arrival index count differs from bag")
    status = folder / "recording.json"
    if status.exists():
        for n, s in read(status).get("streams", {}).items():
            if s["written"] != stats.get(n, {}).get("count", 0):
                errors.append(n + " write count mismatch")
    profile = read(folder / "configuration/profile.json")
    missing = [k for k, t in profile["topics"].items() if t["name"] not in stats]
    out = dict(
        ok=not errors,
        has_data=bool(m["message_count"]),
        errors=errors,
        topics=stats,
        files=files,
        total=m["message_count"],
        missing_roles=missing,
    )
    if save:
        atomic(
            folder / "reports/integrity-failure.json" if errors and old and old.get("ok") else baseline,
            out,
        )
    return out
