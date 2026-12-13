"""Quality gates for decoded sample payloads. Never mutate SQLite on read."""

from metrics import number


def qualify(d):
    h = d.get("hardware")
    if not isinstance(h, dict):
        return d
    n = h.get("npu")
    if isinstance(n, dict):
        if n.get("quality_version") != 1:
            # Before 3.1 the RK devfreq projection carried no per-core coverage.
            # Retain the actual reading separately, including an authentic zero.
            if n.get("load_pct") is not None:
                n["legacy_reported_pct"] = n["load_pct"]
            known = "27700000.npu" in str(n.get("source", "")) or n.get("name") == "27700000.npu"
            if "legacy_reported_pct" in n:
                n.update(
                    quality="legacy_unreliable" if known else "unsupported",
                    reason="历史负载不可用，旧版 RK3576 调频读数不代表忙碌率"
                    if known
                    else "旧版负载来源及统计口径未验证",
                )
            n["load_pct"] = None
        elif n.get("quality") == "valid":
            total = n.get("total_cores")
            cores = n.get("cores_pct")
            if not (
                n.get("load_source") == "rknpu/debugfs"
                and type(total) is int
                and 0 < total <= 16
                and isinstance(cores, dict)
                and total == len(cores) == n.get("valid_cores")
                and all(
                    number(cores.get(f"Core{i}")) and 0 <= cores[f"Core{i}"] <= 100
                    for i in range(total)
                )
                and number(n.get("load_pct"))
                and n["load_pct"] == sum(cores.values()) / total
                and n.get("max_core_pct") == max(cores.values())
            ):
                n.update(quality="invalid", reason="分核来源、覆盖或聚合值不一致")
            elif number(n.get("ttl_ms")) and not (
                number(n.get("age_ms")) and 0 <= n["age_ms"] <= n["ttl_ms"]
            ):
                n.update(quality="stale", reason="分核快照已过期")
        if n.get("quality") != "valid":
            n["load_pct"] = None
            n["max_core_pct"] = None
    return d


def qualified(record):
    if isinstance(record.get("data"), dict):
        qualify(record["data"])
    return record
