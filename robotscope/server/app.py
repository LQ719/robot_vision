#!/usr/bin/env python3
import argparse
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

from history import Writer, encode, read_db, wall_ms
from hub import Hub
from query import query
from collection_view import Collections

ROOT = Path(__file__).resolve().parents[1]
ASSETS = {
    "/": ("index.html", "text/html; charset=utf-8"),
    "/app.js": ("app.js", "text/javascript"),
    "/collection.js": ("collection.js", "text/javascript"),
    "/style.css": ("style.css", "text/css"),
}

# Explicit local ES module allowlist. Never resolve client-supplied filesystem paths.
for asset in (
    "core/api.js",
    "core/store.js",
    "core/metrics.js",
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

    def reply(self, status, mime, body):
        self.send_response(status)
        self.send_header("Content-Type", mime)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header(
            "Content-Security-Policy", "default-src 'self'; object-src 'none'; frame-ancestors 'none'"
        )
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        self.connection.settimeout(4)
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
                    db=str(self.server.path),
                    storage=w.status() if w else None,
                    recording=dict(
                        enabled=self.server.collection.enabled,
                        running=self.server.collection.child is not None
                        and self.server.collection.child.poll() is None,
                    ),
                )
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
        except (KeyError, TypeError, ValueError, OverflowError) as e:
            self.reply(400, "application/json", encode({"error": str(e)}).encode())


def run(options):
    os.umask(0o077)
    path = options.db.resolve()
    if options.session_id and path.exists():
        with closing(read_db(path)) as con:
            if (
                con.execute("SELECT 1 FROM sqlite_master WHERE name='sessions'").fetchone()
                and con.execute("SELECT 1 FROM sessions WHERE id=?", (options.session_id,)).fetchone()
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
    http.path, http.writer, http.hub = path, None, None
    http.collection = Collections(
        options.collection_root,
        options.enable_recording and not options.history,
        options.collection_robot,
        options.collection_environment,
        options.enable_replay,
    )
    receiver = reader = writer = hub = None

    def receive():
        for line in receiver.stdout:
            try:
                hub.ingest(json.loads(line))
            except (KeyError, TypeError, ValueError, AttributeError) as e:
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
                [options.receiver, str(options.telemetry_port), str(options.timeout_ms)],
                stdout=subprocess.PIPE,
            )
            if receiver.stdout.readline() != b'{"kind":"ready"}\n':
                raise RuntimeError(
                    f"Telemetry receiver could not start on 127.0.0.1:{options.telemetry_port}. "
                    "If the port is in use, select another with --telemetry-port."
                )
            writer = Writer(
                path,
                options.session_id or uuid.uuid4().hex,
                wall_ms(),
                options.max_mib,
                options.keep_sessions,
            )
            hub = Hub(writer, options.pre, options.post)
            http.writer, http.hub = writer, hub
            writer.start()
            reader = threading.Thread(target=receive, name="telemetry-input")
            reader.start()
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
    finally:
        stop.set()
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
    p.add_argument("--history", action="store_true")
    p.add_argument("--collection-root", type=Path, default=ROOT / "data/sessions")
    p.add_argument("--collection-robot", default="robot01")
    p.add_argument(
        "--collection-environment", choices=("simulation", "real_robot"), default="simulation"
    )
    p.add_argument(
        "--enable-recording", action="store_true", help="enable local dashboard recording start/stop"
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
    o = p.parse_args()
    if not (0 <= o.pre <= 3600 and 0 <= o.post <= 3600 and 1 <= o.max_mib and 1 <= o.keep_sessions):
        p.error("invalid window or history quota")
    try:
        return run(o)
    except (OSError, RuntimeError, ValueError, sqlite3.Error) as e:
        print(e, file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
