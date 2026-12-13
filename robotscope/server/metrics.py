"""One catalogue and nearest-rank statistics for event and snapshot readers."""

import math

if __package__:
    from .metric_zh import describe
else:
    from metric_zh import describe
from bisect import insort

REGISTRY = {}
ALIASES = {}
AGG = (
    "n",
    "missing",
    "min",
    "mean",
    "p50",
    "p90",
    "p95",
    "p99",
    "max",
    "stddev",
    "bins",
)


def register(namespace, source, sampling, groups):
    for unit, keys in groups.items():
        for key in keys.split():
            field, _, alias = key.partition(":")
            mid = namespace + "." + field
            if mid in REGISTRY or (alias and alias in ALIASES):
                raise ValueError(mid)
            if alias:
                ALIASES[alias] = mid
            duration = unit == "ms" and field not in ("jitter_ms", "offset_ms")
            REGISTRY[mid] = dict(
                id=mid,
                name=field.removesuffix("_ms").replace("_", " "),
                unit=unit,
                type="duration" if duration else "gauge",
                source=source,
                clock_domain="monotonic"
                if sampling != "snapshot" or duration
                else "receiver",
                sampling=sampling,
                aggregation=AGG,
                budget_ms=None,
            )
            describe(mid, REGISTRY[mid])


register(
    "system",
    "agent",
    "snapshot",
    {
        "%": "cpu_pct:cpu mem_pct:mem",
        "B": "mem_available:available mem_used:used",
        "% stall": "cpu_psi memory_psi io_psi",
    },
)
register(
    "hardware",
    "agent",
    "snapshot",
    {"%": "gpu_pct:gpu npu_pct:npu", "°C": "temperature:temp"},
)
for ns in ("thread", "process"):
    register(
        ns,
        "procfs",
        "snapshot",
        {
            "%": "cpu_pct",
            "ms": "runqueue_ms runtime_ms",
            "count": "context_switches migrations faults",
        },
    )
register("process", "procfs", "snapshot", {"count": "threads fd processes", "B": "rss"})
register(
    "agent",
    "agent",
    "snapshot",
    {
        "ms": "collect_ms:collect jitter_ms",
        "count": "queue_dropped:drops reconnects",
        "%": "cpu_pct",
        "B": "rss",
    },
)
register(
    "transport", "agent", "snapshot", {"ms": "rtt_ms:rtt", "B/s": "rx_Bps:rx tx_Bps:tx"}
)
register(
    "ros",
    "observer",
    "per_message",
    {
        "ms": "prepare_to_callback_ms callback_ms interval_ms jitter_ms data_age_ms callback_wait_ms publish_to_receive_ms",
        "count": "sequence_gap backlog",
        "Hz": "hz",
    },
)
register(
    "vision",
    "vision_node",
    "per_frame",
    {
        "ms": "sensor_wait_ms queue_wait_ms decode_ms preprocess_ms inference_ms postprocess_ms tracking_ms fusion_ms serialization_ms publish_ms local_e2e_ms jpeg_ms preview_publish_ms latest_age_ms",
        "ratio": "frame_drop_rate deadline_miss_rate preprocess_share inference_share postprocess_share",
        "count": "overwrites queue_length",
        "Hz": "fps",
    },
)
register(
    "planning",
    "exploration",
    "per_plan",
    {
        "ms": "worker_ms distance_field_ms execution_ms map_update_ms inflation_ms goal_selection_ms astar_ms path_generation_ms replan_wait_ms lock_wait_ms",
        "ratio": "success",
        "count": "nodes retries",
        "m": "path_length",
    },
)
register(
    "control",
    "exploration",
    "per_cycle",
    {
        "ms": "target_period_ms period_ms execution_ms scheduling_delay_ms jitter_ms lock_wait_ms sensor_age_ms response_ms max_observed_ms",
        "count": "period_overrun execution_overrun lock_busy sensor_stale deadline_miss deadline_miss_count consecutive_misses",
        "ratio": "deadline_miss_rate",
    },
)
register(
    "actuation",
    "feedback",
    "per_command",
    {
        "ms": "command_to_feedback_ms obstacle_to_stop_ms brake_decision_to_command_ms command_to_zero_velocity_ms"
    },
)
register(
    "tracing",
    "server",
    "snapshot",
    {"ms": "processing_ms write_ms", "count": "dropped depth", "ratio": "drop_rate"},
)
REGISTRY["vision.inference_ms"]["name"] = "Inference API (RKNN / ONNX)"
for key in ("data_age_ms", "publish_to_receive_ms", "callback_wait_ms"):
    REGISTRY["ros." + key]["clock_domain"] = "source_dependent"


def number(v):
    return type(v) in (int, float) and abs(v) < 1e140 and math.isfinite(v)


def rank(n, p):
    return max(1, math.ceil(p * n / 100))


def quantiles(ordered, ps=(50, 90, 95, 99)):
    n = len(ordered)
    return {str(p): ordered[rank(n, p) - 1] for p in ps if n and (p <= 99 or n >= 1000)}


def accumulate(s, v):
    delta = v - s.get("mean", 0)
    s["n"] = s.get("n", 0) + 1
    s["mean"] = s.get("mean", 0) + delta / s["n"]
    s["m2"] = s.get("m2", 0) + delta * (v - s["mean"])
    s["min"] = min(s.get("min", v), v)
    s["max"] = max(s.get("max", v), v)


def summarize(values, budget=None, *, absolute=False):
    if budget is not None and (not number(budget) or budget <= 0):
        raise ValueError("invalid budget")
    data = []
    missing = 0
    state = {"mean": None, "min": None, "max": None, "stddev": None, "n": 0}
    for v in values:
        if number(v):
            data.append(v)
        else:
            missing += 1
    bins = [0] * 16
    n = len(data)
    if n:
        state = {}
        data.sort()
        for v in data:
            accumulate(state, v)
            bins[min(15, int((v - data[0]) * 16 / (data[-1] - data[0] or 1)))] += 1
        state["stddev"] = math.sqrt(max(0, state.pop("m2") / n))
    return dict(
        **state,
        missing=missing,
        bins=bins,
        percentiles=quantiles(data, (50, 90, 95, 99, 99.9)),
        method="nearest rank · P99.9 n≥1000",
        budget_ms=budget,
        violations=sum((abs(v) if absolute else v)>budget for v in data) if n and budget is not None else None,
        deadline_miss_rate=sum((abs(v) if absolute else v) > budget for v in data) / n
        if n and budget is not None
        else None,
    )


class Window:
    """One series per session/device/instance/process/model/topic and metric."""

    def __init__(self, width_ms, capacity=4096):
        if width_ms <= 0 or capacity <= 0:
            raise ValueError("invalid window")
        self.width = width_ms
        self.capacity = capacity
        self.rows = []
        self.ids = set()

    def add(self, at, identity, value):
        if (
            identity in self.ids
            or not number(at)
            or (self.rows and at < self.rows[-1][0] - self.width)
        ):
            return False
        insort(self.rows, (at, identity, value))
        self.ids.add(identity)
        while (
            len(self.rows) > self.capacity
            or self.rows[0][0] < self.rows[-1][0] - self.width
        ):
            self.ids.remove(self.rows.pop(0)[1])
        return identity in self.ids

    def stats(self, low=-math.inf, high=math.inf, budget=None):
        return summarize((v for t, _, v in self.rows if low <= t <= high), budget)
