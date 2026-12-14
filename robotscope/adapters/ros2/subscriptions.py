"""Bounded observer policy. An explicit deny always wins, even for essential topics."""

import json
import time


class Policy:
    def __init__(self, path, known):
        spec = {}
        if path:
            if path.stat().st_size > 65536:
                raise ValueError("observer config exceeds 64 KiB")
            spec = json.loads(path.read_text())
        if not isinstance(spec, dict) or spec.keys() - {
            "allow",
            "deny",
            "topics",
            "graph_seconds",
            "snapshot_ms",
            "selected_graph",
        }:
            raise ValueError("invalid observer config")
        self.graph = spec.get("graph_seconds", 3)
        self.interval = spec.get("snapshot_ms", 1000)
        self.selected = spec.get("selected_graph", False)
        if (
            type(self.graph) is not int
            or not 1 <= self.graph <= 300
            or type(self.interval) is not int
            or not 250 <= self.interval <= 2000
            or type(self.selected) is not bool
        ):
            raise ValueError("graph_seconds 1..300, snapshot_ms 250..2000, selected_graph boolean")
        for key in ("allow", "deny"):
            names = spec.get(key, [])
            if not isinstance(names, list) or any(
                not isinstance(t, str) or t not in known for t in names
            ):
                raise ValueError(f"{key} must list supported absolute topics")
        self.allow = set(spec.get("allow", known)) - set(spec.get("deny", []))
        self.topics = spec.get("topics", {})
        if not isinstance(self.topics, dict) or self.topics.keys() - set(known):
            raise ValueError("unknown subscription topic")
        for name, cfg in self.topics.items():
            if (
                not isinstance(cfg, dict)
                or cfg.keys() - {"enabled", "essential", "depth", "reliability", "durability"}
                or type(cfg.get("enabled", True)) is not bool
                or type(cfg.get("essential", False)) is not bool
                or type(cfg.get("depth", 1)) is not int
                or not 1 <= cfg.get("depth", 1) <= 32
                or cfg.get("reliability", "best_effort") not in ("best_effort", "reliable")
                or cfg.get("durability", "auto") not in ("auto", "volatile", "transient_local")
            ):
                raise ValueError("invalid QoS or subscription for " + name)
            if not cfg.get("enabled", True):
                self.allow.discard(name)

    def enabled(self, name, limited):
        return name in self.allow and (
            not limited or self.topics.get(name, {}).get("essential", False)
        )


def limited(path):
    if not path:
        return False
    try:
        with path.open() as f:
            state = json.loads(f.read(1024 * 1024))
        agent = state["agent"]
        age = time.monotonic_ns() // 1000000 - state["mono_ms"]
        return not 0 <= age <= max(4000, agent["interval_ms"] * 3) or agent["level"] != "NORMAL"
    except (OSError, ValueError, KeyError, TypeError):
        return True
