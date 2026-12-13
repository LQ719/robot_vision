// The replay cursor and the live clock use the same received-time domain.
// A driver's observation age is relative to the sample, not to the current PC.
export const qualityText = {
  valid: "有效",
  stale: "数据过期",
  unsupported: "未支持",
  permission_denied: "权限不足",
  parse_error: "解析失败",
  missing: "未采集",
  partial: "部分采集",
  invalid: "数据无效",
  request_failed: "请求失败",
  legacy_unreliable: "历史负载不可用",
};
export const qualityName = (q) => qualityText[q] || "状态未知";
export function npuValue(n) {
  return n?.quality === "valid" &&
    n.quality_version === 1 &&
    n.load_source === "rknpu/debugfs" &&
    n.total_cores > 0 &&
    n.valid_cores === n.total_cores &&
    Number.isFinite(n.load_pct) &&
    n.load_pct >= 0 &&
    n.load_pct <= 100
    ? n.load_pct
    : null;
}
export function npuDetails(n, live) {
  const valid = npuValue(n) !== null,
    partial = n?.quality === "partial";
  const pct = (x) => (Number.isFinite(x) ? x + "%" : "不可用");
  const hz = (x) => (Number.isFinite(x) ? x / 1e6 + " MHz" : "未采集");
  const counts = n?.total_cores
    ? String(n.valid_cores) + " / " + n.total_cores
    : "未知";
  const names = Array.from(
    { length: Math.min(16, n?.total_cores || 2) },
    (_, i) => "Core" + i,
  );
  return [
    [
      "NPU 采样状态",
      (live ? "实时" : "历史") +
        " · " +
        (n?.reason || qualityName(n?.quality || "missing")),
    ],
    [
      "NPU 平均 / 最繁忙核心",
      pct(npuValue(n)) + " / " + pct(valid ? n.max_core_pct : null),
    ],
    [
      "NPU 分核覆盖",
      counts +
        " · " +
        names
          .map((k) => k + " " + pct(valid || partial ? n.cores_pct?.[k] : null))
          .join(" · "),
    ],
    ["NPU 当前 / 最高支持频率", hz(n?.hz) + " / " + hz(n?.max_hz)],
    [
      "NPU 负载来源",
      n?.load_source === "rknpu/debugfs"
        ? "RKNPU 分核统计 · " +
          (n.access === "snapshot" ? "授权快照" : "直接读取")
        : "未取得可信分核统计",
    ],
    [
      "驱动窗口 / 采样时龄",
      (Number.isFinite(n?.window_ms) ? n.window_ms + " ms" : "窗口未知") +
        " / " +
        (Number.isFinite(n?.age_ms) ? n.age_ms + " ms" : "未知"),
    ],
  ];
}
export function topicFresh(ros, key) {
  const r = ros?.rates?.[key];
  return (
    !!ros?.available &&
    !r?.timeout &&
    !(
      Number.isFinite(r?.age_s) &&
      Number.isFinite(ros.timeout_s) &&
      r.age_s > ros.timeout_s
    )
  );
}
export function effectiveData(data, elapsed = 0) {
  if (!data) return {};
  const d = { ...data },
    h = d.hardware,
    n = h?.npu;
  if (h) {
    d.hardware = { ...h };
    if (
      Number.isFinite(h.interval_ms) &&
      h.interval_ms > 0 &&
      elapsed + (h.age_ms ?? 0) > 3 * h.interval_ms
    )
      d.hardware = { npu: { quality: "stale", reason: "硬件采样过期" } };
    else if (n) {
      // Snapshot TTL is checked at ingest. The next Agent sample may be slower.
      const expired = Number.isFinite(n.ttl_ms) && (n.age_ms ?? 0) > n.ttl_ms;
      d.hardware.npu = { ...n, load_pct: expired ? null : npuValue(n) };
      if (expired)
        Object.assign(d.hardware.npu, {
          quality: "stale",
          reason: "分核采样已过期",
        });
      else if (n.quality_version !== 1 && Number.isFinite(n.load_pct))
        Object.assign(d.hardware.npu, {
          quality: "legacy_unreliable",
          reason: "历史负载不可用",
        });
    }
  }
  if (d.ros) {
    const ros = (d.ros = {
      ...d.ros,
      rates: { ...d.ros.rates },
      values: { ...d.ros.values },
      vision: { ...d.ros.vision },
    });
    const delta = (elapsed + (ros.age_ms ?? 0)) / 1000;
    for (const [key, r] of Object.entries(ros.rates)) {
      const cur = (ros.rates[key] = { ...r });
      if (Number.isFinite(cur.age_s)) cur.age_s += delta;
      if (!topicFresh(ros, key)) cur.timeout = true;
    }
    for (const map of [ros.values, ros.vision])
      for (const key of Object.keys(map))
        if (!topicFresh(ros, key)) delete map[key];
  }
  return d;
}
