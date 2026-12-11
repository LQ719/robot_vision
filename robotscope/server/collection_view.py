"""Optional capture controls for the existing localhost dashboard."""

import os
from pathlib import Path
import secrets
import shlex
import signal
import sqlite3
import subprocess
import sys
import threading
import uuid
from contextlib import closing

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from capture.session import DEFAULT, MODES, catalog, config, identifier, read


class Collections:
    def __init__(self, root, enabled, robot, environment, enable_replay=False):
        self.root = root.resolve()
        self.enabled = enabled
        self.robot = identifier(robot)
        self.environment = environment
        self.token = secrets.token_hex(24)
        self.lock = threading.Lock()
        self.child = None
        self.last = None
        self.enable_replay = enable_replay
        self.player = None
        self.replay_info = None
        self.profiles = {mode: list(config(DEFAULT, environment, mode)["topics"]) for mode in MODES[1:]}
        reference = ROOT.parent / "validation/robotscope/collection-rk3576.json"
        try:
            report = read(reference)
            self.reference_costs = (
                report.get("averages", {}) if report.get("label") == "isolated_fixture" else {}
            )
        except (OSError, ValueError):
            self.reference_costs = {}

    def view(self, robot=None, session=None, telemetry_session=None):
        items = catalog(self.root)
        result = dict(
            enabled=self.enabled,
            replay_enabled=self.enable_replay,
            token=self.token if self.enabled or self.enable_replay else None,
            environment=self.environment,
            profiles=self.profiles,
            fixture_costs=self.reference_costs,
            sessions=[
                {
                    k: m.get(k)
                    for k in (
                        "robot",
                        "session",
                        "environment",
                        "mode",
                        "state",
                        "labels",
                        "episodes",
                        "started_ns",
                    )
                }
                for m in items
            ],
        )
        with self.lock:
            p = self.child
            result.update(
                owned_session=self.last,
                owned_running=p is not None and p.poll() is None,
                last_exit=p.poll() if p else None,
            )
            result.update(
                replay=self.replay_info,
                replay_exit=self.player.poll() if self.player else None,
                playing=self.player is not None and self.player.poll() is None,
            )
        matches = [
            m
            for m in items
            if (not session or session == m["session"])
            and (not robot or robot == m["robot"])
            and (
                not telemetry_session
                or telemetry_session in (m["session"], (m.get("telemetry") or {}).get("session"))
            )
        ]
        result["matching_sessions"] = len(matches)
        selected = matches[0] if matches and (not telemetry_session or len(matches) == 1) else None
        if selected:
            folder = self.root / identifier(selected["robot"]) / identifier(selected["session"])
            info = dict(
                manifest={k: v for k, v in selected.items() if k != "recording"},
                recording=selected.get("recording"),
            )
            for key, file in (
                ("dataset", "reports/dataset.json"),
                ("preview", "reports/preview.json"),
                ("integrity", "reports/integrity.json"),
            ):
                if (folder / file).is_file():
                    path = folder / file
                    failed = folder / "reports/integrity-failure.json"
                    if (
                        key == "integrity"
                        and failed.is_file()
                        and failed.stat().st_mtime_ns > path.stat().st_mtime_ns
                    ):
                        path = failed
                    info[key] = read(path)
            profile = folder / "configuration/profile.json"
            if profile.is_file():
                cfg = read(profile)
                info["profile"] = {
                    k: cfg.get(k) for k in ("topics", "laser", "budgets", "clock_domain")
                }
            info["dataset_command"] = shlex.join(
                [
                    "robotscope/scripts/run",
                    "collection",
                    "dataset",
                    str(folder),
                    "--out",
                    str(
                        self.root.parent / "datasets" / (selected["robot"] + "-" + selected["session"])
                    ),
                ]
            )
            info["faults"] = [
                {
                    k: v
                    for k, v in read(f).items()
                    if k in ("id", "at_rx_ns", "reason", "observed_pre_s", "observed_post_s")
                }
                for f in sorted((folder / "diagnostics").glob("*.json"))[-100:]
            ]
            info["episodes"] = [read(p) for p in sorted((folder / "episodes").glob("*.json"))[-200:]]
            db = folder / "telemetry/backfill.sqlite"
            if db.is_file():
                with closing(sqlite3.connect(db.as_uri() + "?mode=ro", uri=True)) as con:
                    info["backfill"] = {
                        k: n
                        for k, n in con.execute("SELECT stream,count(*) FROM records GROUP BY stream")
                    }
                    last = con.execute(
                        "SELECT data FROM records WHERE stream='spool_health' ORDER BY seq DESC LIMIT 1"
                    ).fetchone()
                    if last:
                        import json

                        info["board_spool"] = json.loads(last[0])
            info["replay_command"] = shlex.join(
                [
                    "robotscope/scripts/run",
                    "collection",
                    "replay",
                    str(folder),
                    "--domain",
                    "97" if selected["dds_domain"] != 97 else "98",
                    "--kind",
                    "navigation",
                    "--paused",
                ]
            )
            result["selected"] = info
        return result

    def change(self, data, token, sid, telemetry=None):
        if not secrets.compare_digest(self.token, token):
            raise PermissionError("invalid token")
        if data.get("action") in ("play", "end-playback", "pause", "resume", "rate"):
            if not self.enable_replay:
                raise PermissionError("replay control disabled")
            return self.playback(data)
        if not self.enabled:
            raise PermissionError("recording control disabled")
        with self.lock:
            if data.get("action") == "stop":
                if self.child and self.child.poll() is None:
                    self.child.send_signal(signal.SIGTERM)
                return dict(request="stop", session=self.last)
            if data.get("action") != "start" or data.get("mode") not in MODES[1:]:
                raise ValueError("invalid recording request")
            if self.child and self.child.poll() is None:
                raise ValueError("recording process already active")
            session = sid if sid and not (self.root / self.robot / sid).exists() else uuid.uuid4().hex
            command = [
                sys.executable,
                ROOT / "scripts/collection.py",
                "record",
                "--root",
                self.root,
                "--robot",
                self.robot,
                "--session",
                session,
                "--mode",
                data["mode"],
                "--environment",
                self.environment,
            ]
            if telemetry and sid:
                command += ["--telemetry-db", telemetry, "--telemetry-session", sid]
            self.child = subprocess.Popen(command, stdout=subprocess.DEVNULL)
            self.last = session
            return dict(request="start", session=session)

    def playback(self, data):
        import math
        from capture.replay import isolated

        action = data["action"]
        with self.lock:
            running = self.player is not None and self.player.poll() is None
            if action == "end-playback":
                if running:
                    self.player.terminate()
                return dict(request=action)
            if action == "play":
                if running:
                    raise ValueError("a dashboard replay is already active")
                folder = self.root / identifier(data.get("robot")) / identifier(data.get("session"))
                if not folder.resolve().is_relative_to(self.root):
                    raise ValueError("invalid session path")
                m = read(folder / "manifest.json")
                domain = int(data.get("domain", 97))
                isolated(domain, os.getenv("ROS_DOMAIN_ID", "0"), m["dds_domain"])
                rate = float(data.get("rate", 1))
                if not math.isfinite(rate) or not 0 < rate <= 16:
                    raise ValueError("invalid playback rate")
                kind = data.get("kind", "navigation")
                if kind not in ("navigation", "vision") or m["state"] != "stopped":
                    raise ValueError("invalid replay selection")
                command = [
                    sys.executable,
                    ROOT / "scripts/collection.py",
                    "replay",
                    folder,
                    "--domain",
                    str(domain),
                    "--kind",
                    kind,
                    "--rate",
                    str(rate),
                    "--paused",
                ]
                if data.get("fault"):
                    command += ["--fault", identifier(data["fault"])]
                self.player = subprocess.Popen(
                    command, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL
                )
                self.replay_info = dict(
                    robot=m["robot"],
                    session=m["session"],
                    domain=domain,
                    kind=kind,
                    rate=rate,
                    paused=True,
                    fault=data.get("fault"),
                )
            else:
                if not running:
                    raise ValueError("no active dashboard replay")
                v = self.replay_info
                rate = float(data.get("rate", 1))
                if not math.isfinite(rate) or not 0 < rate <= 16:
                    raise ValueError("invalid playback rate")
                command = [
                    sys.executable,
                    ROOT / "scripts/collection.py",
                    "replay-control",
                    self.root / v["robot"] / v["session"],
                    "--domain",
                    str(v["domain"]),
                    action,
                    "--rate",
                    str(rate),
                ]
                if subprocess.run(command, stdout=subprocess.DEVNULL).returncode:
                    raise ValueError("player service unavailable")
                if action == "rate":
                    v["rate"] = rate
                elif action in ("pause", "resume"):
                    v["paused"] = action == "pause"
            return dict(request=action, replay=self.replay_info)

    def close(self):
        with self.lock:
            if self.child and self.child.poll() is None:
                self.child.terminate()
                self.child.wait()
            if self.player and self.player.poll() is None:
                self.player.terminate()
                self.player.wait(10)
