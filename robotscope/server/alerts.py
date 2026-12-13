"""One bounded detector per rule and workload. Only state transitions enter the recorder."""

from collections import OrderedDict, deque
from metrics import number, quantiles, REGISTRY
from profiler import identity, values
import traces

TYPES = {
    "vision_latency_spike": ("vision.local_e2e_ms", "视觉端到端时延超限"),
    "inference_latency_high": ("vision.inference_ms", "推理调用超限"),
    "queue_wait_high": ("vision.queue_wait_ms", "图像排队超限"),
    "control_deadline_miss": ("control.deadline_miss", "控制截止期违约"),
    "control_jitter_high": ("control.jitter_ms", "控制周期误差超限"),
    "planning_timeout": ("planning.execution_ms", "运动规划超时"),
    "sensor_stale": ("control.sensor_stale", "传感器数据过期"),
    "dds_latency_high": ("ros.publish_to_receive_ms", "发布至回调时延超限"),
    "clock_sync_invalid": ("clock", "时钟同步无效"),
    "trace_buffer_overflow": ("loss", "追踪缓冲丢失"),
    "agent_overhead_high": ("agent.collect_ms", "采集耗时超限"),
}
FLAGS = {"clock", "loss", "control.sensor_stale", "control.deadline_miss"}


def rules(policy):
    spec = policy.get("rules", {})
    if not isinstance(spec, dict) or spec.keys() - TYPES.keys():
        raise ValueError("未知时延规则")
    result = {}
    for code, (key, title) in TYPES.items():
        cfg = spec.get(code, {})
        if not isinstance(cfg, dict) or cfg.keys() - {
            "threshold",
            "mode",
            "window",
            "consecutive",
            "cooldown_ms",
            "recovery",
            "level",
            "factor",
            "enabled",
        }:
            raise ValueError("规则字段不合法")
        threshold = cfg.get(
            "threshold", 0 if key in FLAGS else policy.get("budgets_ms", {}).get(key)
        )
        mode = cfg.get("mode", "threshold")
        if mode not in ("threshold", "p99", "baseline") or cfg.get("level", "WARN") not in (
            "WARN",
            "ERROR",
        ):
            raise ValueError("不支持的规则判据或级别")
        if type(cfg.get("enabled", True)) is not bool:
            raise ValueError("enabled 应为布尔值")
        if not cfg.get("enabled", True):
            continue
        if threshold is None and mode != "baseline":
            if cfg:
                raise ValueError("未指定时延预算")
            continue
        if threshold is not None and (not number(threshold) or threshold < 0):
            raise ValueError("无效告警阈值")
        for name, lo, hi in (
            ("window", 1, 2048),
            ("consecutive", 1, 10000),
            ("recovery", 1, 10000),
            ("cooldown_ms", 0, 86400000),
        ):
            if name in cfg and (type(cfg[name]) != int or not lo <= cfg[name] <= hi):
                raise ValueError("无效告警窗口")
        if mode == "p99" and cfg.get("window", 100) < 100:
            raise ValueError("P99 至少需要 100 个有效样本")
        if mode == "baseline" and (not number(cfg.get("factor")) or cfg["factor"] <= 1):
            raise ValueError("基线倍数须大于 1")
        result[key] = (code, title, {**cfg, "threshold": threshold, "mode": mode})
    return result


class Detector:
    def __init__(self, policy=None):
        self.rules = rules(policy or {})
        self.pipelines = {k.split(".")[0] for k in self.rules}
        self.states = OrderedDict()
        self.seen = OrderedDict()
        self.peers = OrderedDict()

    @staticmethod
    def remember(store, key, obj, limit):
        store[key] = obj
        store.move_to_end(key)
        if len(store) > limit:
            store.popitem(last=False)

    def observe(self, origin, k, x, t, s=None):
        if k not in self.rules or not number(x):
            return []
        code, title, cfg = self.rules[k]
        key = (*origin, k)
        q = self.states.get(key)
        if q is None:
            q = dict(
                history=deque(maxlen=cfg.get("window", 100)),
                active=False,
                bad=0,
                good=0,
                until=-1,
                last=-1,
            )
        self.remember(self.states, key, q, 512)
        if t < q["last"]:
            return []
        q["last"] = t
        x = abs(x) if k == "control.jitter_ms" else x
        h = q["history"]
        threshold = cfg["threshold"]
        if cfg["mode"] == "p99":
            h.append(x)
            if len(h) < h.maxlen:
                return []
            x = quantiles(sorted(h), (99,))["99"]
        if cfg["mode"] == "baseline":
            if len(h) < h.maxlen:
                h.append(x)
                return []
            threshold = sum(h) / len(h) * cfg["factor"]
            if x <= threshold:
                h.append(x)
        high = x > threshold
        q["bad"] = q["bad"] + 1 if high else 0
        q["good"] = 0 if high else q["good"] + 1
        if high and not q["active"] and t >= q["until"] and q["bad"] >= cfg.get("consecutive", 1):
            q["active"] = True
            q["until"] = t + cfg.get("cooldown_ms", 30000)
        elif not high and q["active"] and q["good"] >= cfg.get("recovery", 1):
            q["active"] = False
        else:
            return []
        unit = REGISTRY.get(k, {}).get("unit", "")
        method = {"threshold": "观测值", "p99": "滚动 P99", "baseline": "相对基线"}[cfg["mode"]]
        return [
            dict(
                type=code if high else "latency_recovered",
                rule=code,
                level=cfg.get("level", "WARN") if high else "INFO",
                pid=None,
                trace_id=s and s["trace_id"],
                span_id=s and s["span_id"],
                metric=k,
                value=x,
                threshold=threshold,
                detail=f"{title}{'触发' if high else '恢复'}，{method} {x:.5g} {unit}，门限 {threshold:.5g} {unit}",
            )
        ]

    def batch(self, spans, now, loss, unique=None):
        events = []
        for s in sorted(spans, key=lambda a: a["end_ns"]):
            device = s["device_id"], s["agent_instance"]
            ident = (*device, s["trace_id"], s["process_instance_id"], s["span_id"])
            if ident in self.seen:
                continue
            self.remember(self.seen, ident, True, 16384)
            if unique is not None:
                unique.append(s)
            pipeline = s["pipeline"]
            if ("vision" if pipeline in ("fusion", "preview") else pipeline) in self.pipelines:
                key = (*device, *identity(s))
                for k, x in values(s):
                    events += self.observe(key, k, x, now, s)
            if "ros.publish_to_receive_ms" in self.rules and (
                s["stage"] == "publish" or (s["pipeline"] == "ros" and s["parent_span_id"])
            ):
                match = (s["trace_id"], s["parent_span_id"])
                peer = self.peers.pop(match, None)
                if peer:
                    traces.reconstruct([s, peer])
                    cb = peer if s["stage"] == "publish" else s
                    if (cb["device_id"], cb["agent_instance"]) == device:
                        events += self.observe(
                            (*device, *identity(cb)),
                            "ros.publish_to_receive_ms",
                            cb["attributes"].get("publish_to_receive_ms"),
                            now,
                            cb,
                        )
                else:
                    self.remember(self.peers, match, s, 512)
        if loss is not None:
            events += self.observe(
                (*device, s["process_instance_id"]), "loss", loss, now, spans[-1]
            )
        return events

    def sample(self, key, data, now):
        events = self.observe(
            key, "agent.collect_ms", (data.get("agent") or {}).get("collect_ms"), now
        )
        synced = ((data.get("ros") or {}).get("clock_quality") or {}).get("synced")
        if type(synced) is bool:
            events += self.observe(key, "clock", int(not synced), now)
        return events
