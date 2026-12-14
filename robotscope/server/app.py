#!/usr/bin/env python3
import argparse
import ipaddress
import traces
import profiler
import correlation
import alerts
import retention
import errno
import json
import os
import signal
import sqlite3
import subprocess
import sys
import threading
import uuid
from contextlib import closing
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

from metrics import REGISTRY, ALIASES
from history import Writer, encode, read_db, wall_ms
from hub import Hub
from query import query
from collection_view import Collections
from preview import Preview
from missions import Missions
from mission_sync import MissionSync
from experiments import Experiments, Lab

ROOT = Path(__file__).resolve().parents[1]
ASSETS = {
    "/": ("index.html", "text/html; charset=utf-8"),
    "/workbench.css": ("workbench.css", "text/css"),
    "/app.js": ("app.js", "text/javascript"),
    "/collection.js": ("collection.js", "text/javascript"),
    "/style.css": ("style.css", "text/css"),
}

# Explicit local ES module allowlist. Never resolve client-supplied filesystem paths.
for asset in (
    "core/api.js",
    "core/evidence.js",
    "core/interpret.js",
    "components/business.js",
    "components/distribution.js",
    "components/spatial.js",
    "pages/experiments.js",
    "pages/missions.js",
    "pages/workbench.js",
    "pages/latency.js",
    "components/profileCharts.js",
    "components/waterfall.js",
    "components/correlation.js",
    "core/store.js",
    "core/metrics.js",
    "core/pairing.js",
    "core/quality.js",
    "components/ui.js",
    "components/tables.js",
    "components/charts.js",
    "components/timeline.js",
    "pages/overview.js",
    "pages/process.js",
    "pages/network.js",
    "pages/robot.js",
    "pages/events.js",
    "pages/history.js",
    "pages/incidents.js",
):
    ASSETS["/" + asset] = (asset, "text/javascript")


class Server(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True

    def __init__(self, *args):
        self.slots = threading.BoundedSemaphore(32)
        super().__init__(*args)

    def process_request(self, request, address):
        if not self.slots.acquire(False):
            self.shutdown_request(request)
            return
        try:
            super().process_request(request, address)
        except BaseException:
            self.slots.release()
            raise

    def process_request_thread(self, request, address):
        try:
            super().process_request_thread(request, address)
        finally:
            self.slots.release()


class Handler(BaseHTTPRequestHandler):
    # Apply the socket timeout before the server reads the first request line.
    timeout = 4

    def do_POST(self):
        try:
            if self.path != "/api/collection":
                self.reply(404, "text/plain", b"Not found")
                return
            origin = self.headers.get("Origin")
            host = self.headers.get("Host", "")
            if (
                urlsplit("//" + host).hostname not in ("localhost", "127.0.0.1", "::1")
                or origin
                and (urlsplit(origin).scheme != "http" or urlsplit(origin).netloc != host)
            ):
                raise PermissionError("loopback same-origin request required")
            length = int(self.headers.get("Content-Length", "0"))
            if not 0 < length <= 1024 or self.headers.get_content_type() != "application/json":
                raise ValueError("expected bounded JSON request")
            args = json.loads(self.rfile.read(length))
            if not isinstance(args, dict):
                raise ValueError("invalid request")
            writer = self.server.writer
            result = self.server.collection.change(
                args,
                self.headers.get("X-RobotScope-Token", ""),
                writer.session if writer else None,
                self.server.path,
            )
            self.reply(202, "application/json", encode(result).encode())
        except (ValueError, TypeError) as exc:
            self.reply(400, "application/json", encode(dict(error=str(exc))).encode())
        except PermissionError as exc:
            self.reply(403, "application/json", encode(dict(error=str(exc))).encode())
        except OSError as exc:
            self.reply(503, "application/json", encode(dict(error=str(exc))).encode())

    def log_message(self, *args):
        pass

    def reply(self, status, mime, body, filename=None, headers=None):
        self.send_response(status)
        self.send_header("Content-Type", mime)
        if filename:
            self.send_header("Content-Disposition", f'attachment; filename="{filename}"')
        for k, v in (headers or {}).items():
            self.send_header(k, v)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header(
            "Content-Security-Policy",
            "default-src 'self'; img-src 'self' blob:; object-src 'none'; frame-ancestors 'none'",
        )
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        url = urlsplit(self.path)
        try:
            if url.path in ASSETS:
                file, mime = ASSETS[url.path]
                self.reply(200, mime, (ROOT / "dashboard" / file).read_bytes())
                return
            args = {k: v[-1] for k, v in parse_qs(url.query).items()}
            if url.path == "/api/status":
                w = self.server.writer
                result = dict(
                    session=w.session if w else None,
                    mode="live" if w else "history",
                    server_ms=wall_ms(),
                    version="3.1",
                    settings=getattr(self.server, "settings", {}),
                    db=str(self.server.path),
                    storage=w.status() if w else None,
                    recording=dict(
                        enabled=self.server.collection.enabled,
                        running=self.server.collection.child is not None
                        and self.server.collection.child.poll() is None,
                    ),
                )
            elif url.path == "/api/trace-minutes":
                with closing(read_db(self.server.path)) as con:
                    result = retention.minutes(con, args)
            elif url.path == "/api/profile":
                with closing(read_db(self.server.path)) as con:
                    if args.get("context") == "monitor":
                        resources, partial = correlation.snapshots(con, args)
                        result = dict(
                            groups=[],
                            resources=resources,
                            sample_limit=partial,
                            minutes=retention.minutes(con, args, 64),
                        )
                    else:
                        result = profiler.profile(con, args, getattr(self.server, "override", None))
            elif url.path == "/api/traces":
                with closing(read_db(self.server.path)) as con:
                    rows = traces.read(con, args)
                    result = traces.reconstruct(rows) if args.get("trace") else rows
                    if args.get("trace") and args.get("evidence") == "1":
                        result["evidence"] = correlation.evidence(con, args, result["spans"])
            elif url.path == "/api/metrics":
                result = dict(metrics=REGISTRY, aliases=ALIASES)
            elif url.path == "/api/preview":
                writer = self.server.writer
                if self.server.hub and not self.server.hub.preview_allowed(
                    (args.get("device"), args.get("instance"))
                ):
                    self.reply(204, "image/jpeg", b"")
                    return
                result = self.server.preview.frame(args, writer.session if writer else None)
                if not result:
                    self.reply(204, "image/jpeg", b"")
                else:
                    meta, jpg = result
                    from urllib.parse import quote

                    self.reply(
                        200,
                        "image/jpeg",
                        jpg,
                        headers={"X-Frame-Info": quote(json.dumps(meta, separators=(",", ":")))},
                    )
                return
            elif url.path == "/api/diagnostic-report":
                with closing(read_db(self.server.path)) as con:
                    con.execute("BEGIN")
                    data = query(con, "incident", dict(args, focus="1", limit="1"))
                    related = []
                    if data:
                        related = [
                            dict(row)
                            for row in con.execute(
                                """SELECT e.id,e.at_ms,e.level,e.type,e.pid,e.detail
                          FROM incident_records m JOIN events e ON e.session=m.session AND e.id=m.id
                          WHERE m.incident_id=? ORDER BY e.id,e.ordinal LIMIT 128""",
                                (data["incident_id"],),
                            )
                        ]
                if not data:
                    self.reply(404, "application/json", b"{}")
                    return
                report = {
                    k: data.get(k)
                    for k in (
                        "incident_id",
                        "device",
                        "instance",
                        "session",
                        "state",
                        "at_ms",
                        "last_trigger_ms",
                        "first_id",
                        "last_trigger_id",
                        "configured_window_ms",
                        "coverage",
                        "sample_coverage",
                        "gaps",
                        "focus_records",
                        "clues",
                        "artifacts",
                    )
                }
                report.update(
                    product="RobotScope 3.1",
                    generated_ms=wall_ms(),
                    triggers=json.loads(data["triggers"]),
                    source="SQLite incident_records / records",
                    root_cause=None,
                    related_events=related,
                    unknowns=[
                        "根因与实际业务影响需独立证据",
                        "窗口封存时间不能用于确定业务恢复时间",
                    ],
                    next_checks=data.get("clues")
                    or ["按触发时刻对齐同一实例的资源、话题接收、任务状态和原始日志。"],
                    evidence_limit="触发附近的实际样本投影。完整记录可按会话、实例和故障编号分页读取。",
                )
                self.reply(
                    200, "application/json", encode(report).encode(), "robotscope-incident.json"
                )
                return
            elif url.path == "/api/missions":
                result = self.server.missions.catalog()
            elif url.path == "/api/mission":
                result = self.server.missions.load(args.get("id"))
            elif url.path == "/api/detections":
                result = self.server.missions.detections(
                    args.get("id"), args.get("offset", 0), args.get("limit", 12)
                )
            elif url.path == "/api/lab":
                result = (
                    self.server.lab.load(args["id"]) if "id" in args else self.server.lab.catalog()
                )
            elif url.path == "/api/experiments":
                result = self.server.experiments.catalog()
            elif url.path == "/api/experiment":
                result = self.server.experiments.data(args.get("id"), args.get("file"))
            elif url.path in ("/api/mission-asset", "/api/experiment-asset"):
                if url.path == "/api/mission-asset":
                    name, mime, data = self.server.missions.asset(
                        args.get("id"), args.get("kind"), args.get("object")
                    )
                else:
                    name, mime, data = self.server.experiments.asset(
                        args.get("id"), args.get("file")
                    )
                self.reply(200, mime, data, name if args.get("download") == "1" else None)
                return
            elif url.path == "/api/collection":
                result = self.server.collection.view(
                    args.get("robot"), args.get("session"), args.get("telemetry_session")
                )
            elif url.path == "/api/live" and self.server.hub:
                hub = self.server.hub
                after = int(
                    self.headers.get("Last-Event-ID") or args.get("after", max(0, hub.index - 30))
                )
                self.send_response(200)
                self.send_header("Content-Type", "text/event-stream")
                self.send_header("Cache-Control", "no-cache")
                self.end_headers()
                while not hub.done:
                    rows = hub.live(after)
                    if not rows:
                        self.wfile.write(b": heartbeat\n\n")
                    for i, payload in rows:
                        self.wfile.write(f"id: {i}\ndata: {payload}\n\n".encode())
                        after = i
                    self.wfile.flush()
                return
            elif url.path in {
                "/api/" + name
                for name in (
                    "distribution",
                    "lifecycles",
                    "window",
                    "timeline",
                    "latest",
                    "trends",
                    "summary",
                    "sessions",
                    "devices",
                    "records",
                    "events",
                    "incidents",
                    "incident",
                    "artifacts",
                )
            }:
                with closing(read_db(self.server.path)) as con:
                    con.execute("BEGIN")
                    result = query(con, url.path[5:], args)
            else:
                self.reply(404, "text/plain", b"Not found")
                return
            self.reply(200, "application/json", encode(result).encode())
        except (BrokenPipeError, ConnectionResetError, TimeoutError):
            return
        except (sqlite3.Error, OSError) as e:
            self.reply(503, "application/json", encode({"error": str(e)}).encode())
        except (KeyError, TypeError, ValueError, OverflowError, RecursionError, ImportError) as e:
            self.reply(400, "application/json", encode({"error": str(e)}).encode())


def run(options):
    os.umask(0o077)
    path = options.db.resolve()
    policy = profiler.config(getattr(options, "latency_config", None))
    if not options.history:
        policy.setdefault("ros_detail_ms", 1000)
    alerts.rules(policy)
    if options.session_id and path.exists():
        with closing(read_db(path)) as con:
            if (
                con.execute("SELECT 1 FROM sqlite_master WHERE name='sessions'").fetchone()
                and con.execute(
                    "SELECT 1 FROM sessions WHERE id=?", (options.session_id,)
                ).fetchone()
            ):
                raise ValueError("this telemetry session already exists")
    stop = threading.Event()
    reason = ["signal"]

    def stopping(sig, _):
        reason[0] = signal.Signals(sig).name
        stop.set()

    for sig in (signal.SIGINT, signal.SIGTERM):
        signal.signal(sig, stopping)
    try:
        http = Server(("127.0.0.1", options.port), Handler)
    except OSError as exc:
        if exc.errno == errno.EADDRINUSE:
            raise RuntimeError(
                f"Dashboard port 127.0.0.1:{options.port} is already in use. "
                "Choose another --port or use --port 0 for a free port."
            ) from exc
        raise
    http.timeout = 0.15
    http.preview = Preview(options.preview_root if not options.history else None)
    http.missions = Missions(options.mission_root)
    http.experiments = Experiments(ROOT.parent)
    http.lab = Lab(options.lab_root)
    http.settings = dict(
        mission_root=str(http.missions.files.root),
        collection_root=str(options.collection_root.resolve()),
        preview_enabled=bool(http.preview.root),
        enable_replay=options.enable_replay,
        pre_s=None if options.history else options.pre,
        post_s=None if options.history else options.post,
        max_mib=None if options.history else options.max_mib,
        wire_version=1,
        telemetry_bind=options.telemetry_bind,
        telemetry_port=options.telemetry_port,
        stale_periods=getattr(options, "stale_periods", 3),
    )
    http.override = policy if options.history else None
    http.path, http.writer, http.hub = path, None, None
    http.collection = Collections(
        options.collection_root,
        options.enable_recording and not options.history,
        options.collection_robot,
        options.collection_environment,
        options.enable_replay,
    )
    receiver = reader = writer = hub = None
    sync = None

    def receive():
        for line in receiver.stdout:
            try:
                hub.ingest(json.loads(line))
            except (
                KeyError,
                TypeError,
                ValueError,
                AttributeError,
                RecursionError,
                OverflowError,
            ) as e:
                print(f"discarded invalid telemetry: {e}", file=sys.stderr)
        if not stop.is_set():
            reason[0] = "receiver exited"
            stop.set()

    try:
        if options.history:
            with closing(read_db(path)) as con:
                query(con, "sessions", {})
        else:
            receiver = subprocess.Popen(
                [options.receiver, str(options.telemetry_port), str(options.timeout_ms)]
                + ([options.telemetry_bind, options.allow_peer] if options.allow_peer else []),
                stdout=subprocess.PIPE,
            )
            if receiver.stdout.readline() != b'{"kind":"ready"}\n':
                raise RuntimeError(
                    f"Telemetry receiver could not start on {options.telemetry_bind}:{options.telemetry_port}. "
                    "If the port is in use, select another with --telemetry-port."
                )
            writer = Writer(
                path,
                options.session_id or uuid.uuid4().hex,
                wall_ms(),
                options.max_mib,
                options.keep_sessions,
                profile=policy,
            )
            hub = Hub(writer, options.pre, options.post)
            http.writer, http.hub = writer, hub
            writer.start()
            reader = threading.Thread(target=receive, name="telemetry-input")
            reader.start()
            sync = MissionSync(http.missions.files.root, ROOT / "data/mission-sync.json")
            http.settings["mission_sync"] = sync.poll()
        print(
            f"RobotScope http://127.0.0.1:{http.server_port} "
            + (f"session={writer.session}" if writer else "history"),
            flush=True,
        )
        if options.ready_fd is not None:
            with os.fdopen(options.ready_fd, "wb") as notify:
                notify.write(b"1")
        while not stop.is_set():
            http.handle_request()
            if hub:
                hub.expire()
            if sync:
                http.settings["mission_sync"] = sync.poll()
    finally:
        stop.set()
        if sync:
            sync.close()
        http.collection.close()
        if receiver:
            receiver.terminate()
            if reader:
                reader.join(5)
            try:
                receiver.wait(3)
            except subprocess.TimeoutExpired:
                receiver.kill()
                receiver.wait()
            receiver.stdout.close()
        if hub:
            hub.expire(True)
        if writer:
            writer.reason = reason[0]
            writer.stopping.set()
            writer.join()
            if writer.error:
                print("storage:", writer.error, writer.status(), file=sys.stderr)
        http.server_close()
    return int(reason[0] == "receiver exited" or bool(writer and writer.error))


def main():
    p = argparse.ArgumentParser(description="Read-only RobotScope dashboard")
    p.add_argument("--db", type=Path, default=ROOT / "data/history.sqlite")
    p.add_argument("--lab-root", type=Path, default=ROOT / "data/lab")
    p.add_argument("--latency-config", type=Path)
    p.add_argument(
        "--stale-periods", type=int, choices=range(1, 31), default=3, help="实时值过期的采样周期数"
    )
    p.add_argument("--history", action="store_true")
    p.add_argument("--mission-root", type=Path, default=ROOT.parent / "ros2_ws/exploration_runs")
    p.add_argument("--preview-root", type=Path)
    p.add_argument("--collection-root", type=Path, default=ROOT / "data/sessions")
    p.add_argument("--collection-robot", default="robot01")
    p.add_argument(
        "--collection-environment", choices=("simulation", "real_robot"), default="simulation"
    )
    p.add_argument(
        "--enable-recording",
        action="store_true",
        help="enable local dashboard recording start/stop",
    )
    p.add_argument(
        "--enable-replay", action="store_true", help="enable localhost isolated sensor playback"
    )
    p.add_argument("--session-id", help="use the recording manifest's Session ID")
    p.add_argument("--receiver", default=ROOT / "build/robotscope-receiver")
    p.add_argument("--port", type=int, default=9410)
    p.add_argument("--ready-fd", type=int, help=argparse.SUPPRESS)
    p.add_argument("--telemetry-port", type=int, default=9411)
    p.add_argument("--timeout-ms", type=int, default=5000)
    p.add_argument("--pre", type=int, default=60)
    p.add_argument("--post", type=int, default=30)
    p.add_argument("--max-mib", type=int, default=256)
    p.add_argument("--keep-sessions", type=int, default=20)
    p.add_argument(
        "--telemetry-bind", default="127.0.0.1", help="指定遥测 IPv4，非回环须配合 --allow-peer"
    )
    p.add_argument("--allow-peer", help="仅接受该可信局域网 IPv4 的遥测连接")
    p.add_argument("--server-config", type=Path, help="JSON 格式的监听和历史配额参数")
    preliminary, _ = p.parse_known_args()
    allowed = {
        "port",
        "telemetry_port",
        "telemetry_bind",
        "allow_peer",
        "timeout_ms",
        "pre",
        "post",
        "max_mib",
        "keep_sessions",
        "stale_periods",
    }
    if preliminary.server_config:
        try:
            settings = json.loads(preliminary.server_config.read_text())
            if (
                not isinstance(settings, dict)
                or settings.keys() - allowed
                or any(
                    type(v) is not (str if name in {"allow_peer", "telemetry_bind"} else int)
                    for name, v in settings.items()
                )
            ):
                p.error("invalid server configuration key or type")
            p.set_defaults(**settings)
        except (OSError, ValueError) as exc:
            p.error(str(exc))
    o = p.parse_args()
    try:
        bind = ipaddress.IPv4Address(o.telemetry_bind)
        peer = ipaddress.IPv4Address(o.allow_peer) if o.allow_peer else None
    except ValueError as exc:
        p.error(str(exc))
    private = [
        ipaddress.ip_network(net) for net in ("10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16")
    ]
    if bind != ipaddress.IPv4Address("127.0.0.1") or peer:
        if not peer or not all(any(addr in net for net in private) for addr in (bind, peer)):
            p.error("trusted LAN requires private --telemetry-bind and --allow-peer IPv4 addresses")
    if not (
        0 <= o.port <= 65535
        and 1 <= o.telemetry_port <= 65535
        and 200 <= o.timeout_ms <= 60000
        and 1 <= o.stale_periods <= 30
    ):
        p.error("invalid port, timeout or stale periods")
    if not (0 <= o.pre <= 3600 and 0 <= o.post <= 3600 and 1 <= o.max_mib and 1 <= o.keep_sessions):
        p.error("invalid window or history quota")
    try:
        return run(o)
    except (OSError, RuntimeError, ValueError, sqlite3.Error) as e:
        print(e, file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
