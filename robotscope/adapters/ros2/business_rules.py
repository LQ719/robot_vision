"""Optional, operator-calibrated rules for continuous measurements from one result source."""

import math

METRICS = {
    "input_fps",
    "detection_fps",
    "inference_ms",
    "queue_wait_ms",
    "queue_length",
    "local_arrival_to_result_ms",
}


class BusinessRules:
    def __init__(self, rules=()):
        if not isinstance(rules, (tuple, list)) or len(rules) > 32:
            raise ValueError("rules must be an array with at most 32 entries")
        self.rules = []
        self.state = {}
        for raw in rules:
            if not isinstance(raw, dict):
                raise ValueError("invalid business rule")
            name = raw.get("name")
            if (
                not isinstance(name, str)
                or not 1 <= len(name) <= 80
                or any(r["name"] == name for r in self.rules)
            ):
                raise ValueError("business rules require unique names")
            if raw.get("metric") not in METRICS or raw.get("direction") not in ("above", "below"):
                raise ValueError("unknown metric or direction")
            if not isinstance(raw.get("topic"), str) or not raw["topic"].startswith("/"):
                raise ValueError("business rule requires a result topic")
            for k in ("trigger", "clear", "hold_s", "clear_s", "max_gap_s"):
                if type(raw.get(k)) not in (int, float) or not math.isfinite(raw[k]):
                    raise ValueError("rule requires finite " + k)
            if min(raw["hold_s"], raw["clear_s"], raw["max_gap_s"]) <= 0:
                raise ValueError("rule durations must be positive")
            if (raw["direction"] == "above" and raw["clear"] > raw["trigger"]) or (
                raw["direction"] == "below" and raw["clear"] < raw["trigger"]
            ):
                raise ValueError("recovery threshold is on the wrong side of the trigger")
            self.rules.append(raw.copy())

    def observe(self, topic, data, now, identity, log):
        for r in self.rules:
            if r["topic"] != topic:
                continue
            key = r["name"]
            v = data.get(r["metric"])
            if type(v) not in (int, float) or not math.isfinite(v):
                self.state.pop(key, None)
                continue
            state = self.state.get(key)
            if (
                state is None
                or state["identity"] != identity
                or not 0 < now - state["last"] <= r["max_gap_s"]
            ):
                state = self.state[key] = dict(
                    identity=identity, active=False, since=None, last=now
                )
            state["last"] = now
            active = state["active"]
            above = r["direction"] == "above"
            condition = (
                (v <= r["clear"] if above else v >= r["clear"])
                if active
                else (v > r["trigger"] if above else v < r["trigger"])
            )
            if not condition:
                state["since"] = None
                continue
            if state["since"] is None:
                state["since"] = now
            elapsed = now - state["since"]
            if elapsed >= (r["clear_s"] if active else r["hold_s"]):
                log(
                    "business_rule_recovered" if active else "business_rule_active",
                    "INFO" if active else "WARN",
                    f"{topic} · {key} · {r['metric']}={v:.3g} · {elapsed:.2f}s · trigger={r['trigger']} clear={r['clear']}",
                )
                state.update(active=not active, since=None)
