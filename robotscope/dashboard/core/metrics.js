import { npuValue } from "./quality.js";
export const valid = Number.isFinite;
export const exceeds = (mid, value, budget) =>
  valid(value) &&
  valid(budget) &&
  (mid === "control.jitter_ms" ? Math.abs(value) : value) > budget;

const formatters = new Map();
export function fmt(n, digits = 1) {
  if (!valid(n)) return "—";
  if (!formatters.has(digits))
    formatters.set(
      digits,
      new Intl.NumberFormat("zh-CN", { maximumFractionDigits: digits }),
    );
  return formatters.get(digits).format(n);
}
export const scale = (n, unit) => (valid(n) ? n / unit : null);
export const mib = (n) => fmt(scale(n, 2 ** 20));
export const gib = (n) => fmt(scale(n, 2 ** 30), 2);
const longTime = new Intl.DateTimeFormat("zh-CN", {
  year: "numeric",
  month: "numeric",
  day: "numeric",
  hour: "2-digit",
  minute: "2-digit",
  second: "2-digit",
  hourCycle: "h23",
});
const shortTime = new Intl.DateTimeFormat("zh-CN", {
  hour: "2-digit",
  minute: "2-digit",
  second: "2-digit",
  hourCycle: "h23",
});
export const ts = (t) => (valid(t) ? longTime.format(t) : "—");
export const clock = (t) => (valid(t) ? shortTime.format(t) : "—");
export const duration = (ms) =>
  !valid(ms)
    ? "—"
    : ms < 60000
      ? fmt(ms / 1000, 1) + " 秒"
      : ms < 3600000
        ? fmt(ms / 60000, 1) + " 分钟"
        : fmt(ms / 3600000, 2) + " 小时";
export function rate(n) {
  if (!valid(n)) return "—";
  const i = n >= 2 ** 20 ? 2 : n >= 1024 ? 1 : 0;
  return fmt(n / 1024 ** i) + " " + ["B/s", "KiB/s", "MiB/s"][i];
}
export function sumKnown(values) {
  return values.length && values.every(valid)
    ? values.reduce((a, b) => a + b, 0)
    : null;
}
export function maximum(values) {
  const numbers = values.filter(valid);
  return numbers.length ? Math.max(...numbers) : null;
}
export const percent = (used, total) =>
  valid(used) && valid(total) && total > 0 ? (100 * used) / total : null;
export function interfaceRate(interfaces, key, group = "external") {
  if (!Array.isArray(interfaces) || !interfaces.length) return null;
  const rows = interfaces.filter(
    (i) =>
      group === "all" ||
      (group === "external" ? i.name !== "lo" : i.name === group),
  );
  if (!rows.length) return null;
  return sumKnown(rows.map((i) => i[key + "_Bps"]));
}
export function metric(r, key) {
  const d = r?.data || {},
    s = d.system || {},
    h = d.hardware || {},
    a = d.agent || {};
  switch (key) {
    case "cpu":
      return s.cpu_pct;
    case "mem":
      return s.mem_pct;
    case "available":
      return s.mem_available;
    case "used":
      return valid(s.mem_total) && valid(s.mem_available)
        ? s.mem_total - s.mem_available
        : null;
    case "temp":
      return maximum((h.temperatures || []).map((t) => t.celsius));
    case "gpu":
      return h.gpu?.load_pct;
    case "npu":
      return npuValue(h.npu);
    case "throughput": {
      const rx = metric(r, "rx"),
        tx = metric(r, "tx");
      return valid(rx) && valid(tx) ? rx + tx : null;
    }
    case "rx":
    case "tx":
      return interfaceRate(d.network?.interfaces, key);
    case "rtt":
      return a.rtt_ms;
    case "collect":
      return a.collect_ms;
    case "drops":
      return a.queue_dropped;
    case "processes":
      return d.processes?.length;
    default:
      return null;
  }
}
export const instanceKey = (d, i) => JSON.stringify([d, i]);
export const processKey = (p) => JSON.stringify([p.pid, p.start_ticks]);
export function processAt(record, identity) {
  return record?.data?.processes?.find(
    (p) => p.start_ticks != null && processKey(p) === identity,
  );
}
export const interval = (r) =>
  r?.data?.agent?.interval_ms || r?.data?.metadata?.interval_ms || 1000;
export function continuous(a, b) {
  return (
    a &&
    b &&
    a.session === b.session &&
    a.device === b.device &&
    a.instance === b.instance &&
    (a.seq == null || b.seq == null || b.seq === a.seq + 1) &&
    b.received_ms - a.received_ms <= 3 * Math.max(interval(a), interval(b)) &&
    (a.data?.mono_ms == null ||
      b.data?.mono_ms == null ||
      b.data.mono_ms > a.data.mono_ms)
  );
}
export function counterRate(previous, current, before, after) {
  if (
    !continuous(previous, current) ||
    !valid(before) ||
    !valid(after) ||
    after < before ||
    previous.data?.metadata?.boot_id !== current.data?.metadata?.boot_id
  )
    return null;
  const a = previous.data?.mono_ms,
    b = current.data?.mono_ms;
  return valid(a) && valid(b) && b > a
    ? ((after - before) * 1000) / (b - a)
    : null;
}
export const names = {
  latency_recovered: "时延告警恢复",
  vision_latency_spike: "视觉端到端时延超限",
  inference_latency_high: "推理调用超限",
  queue_wait_high: "图像排队超限",
  control_deadline_miss: "控制截止期违约",
  control_jitter_high: "控制周期误差超限",
  planning_timeout: "运动规划超时",
  sensor_stale: "传感器数据过期",
  dds_latency_high: "发布至回调时延超限",
  clock_sync_invalid: "时钟同步无效",
  trace_buffer_overflow: "追踪缓冲丢失",
  agent_overhead_high: "采集耗时超限",
  agent_connected: "采集 Agent 已连接",
  agent_stopped: "采集 Agent 已停止",
  process_seen: "发现进程",
  process_disappeared: "监控进程消失",
  process_exited: "内核报告进程退出状态",
  qos_incompatible: "发现端点 QoS 策略不匹配",
  dds_message_lost: "订阅中间件报告消息丢失",
  qos_pair_changed: "原不匹配端点组合已变化",
  business_rule_active: "业务观测越过配置阈值",
  business_rule_recovered: "业务指标回到配置恢复范围",
  cpu_high: "CPU 持续高负载",
  rss_growth: "进程内存增长",
  fd_high: "文件描述符数量过高",
  thread_high: "线程数量过高",
  thread_created: "发现线程",
  thread_exited: "线程退出",
  link_lost: "遥测连接断开",
  link_restored: "遥测连接恢复",
  sensor_timeout: "传感器接收超时",
  sensor_restored: "传感器恢复",
  vision_result_timeout: "视觉结果超时",
  inference_error: "推理相关错误日志",
  interface_error: "网络接口异常",
  task_transition: "任务状态转换",
  task_error: "任务状态异常",
  stop_feedback_missing: "停车反馈缺失",
  sequence_gap: "遥测序列缺口",
  sequence_duplicate: "重复遥测序号",
  sequence_out_of_order: "遥测乱序",
  collector_error: "采集器失败",
  endpoints_changed: "ROS 端点变化",
  clock_rewind: "ROS 时钟回拨",
  rosout: "ROS 日志",
  transition_gap: "状态转换缺口",
  monitor_throttled: "监控采样降频",
  monitor_restored: "监控采样恢复",
};
export const reasonText = (raw) => {
  if (!raw) return "暂无数据";
  if (/adapter disabled/i.test(raw)) return "观察器未启用";
  if (/permission denied|operation not permitted/i.test(raw)) return "权限不足";
  if (/stale/i.test(raw)) return "快照已过期";
  if (/no matching devfreq/i.test(raw)) return "未发现匹配设备";
  if (/not mounted/i.test(raw)) return "调试文件系统未挂载";
  if (/missing|unreadable/i.test(raw)) return "字段缺失或不可读";
  if (/not supported/i.test(raw)) return "不支持";
  return "采集状态需核查";
};
export const levelTone = (level) =>
  ({
    WARN: "warn",
    ERROR: "error",
    FATAL: "error",
    INFO: "info",
    DEBUG: "muted",
  })[level] || "muted";
export const states = {
  R: "运行",
  S: "可中断睡眠",
  D: "不可中断睡眠",
  Z: "僵尸",
  T: "已停止",
  t: "跟踪停止",
  I: "空闲",
  X: "已死亡",
};
export const windowState = (s) =>
  ({
    complete: "窗口已封存",
    open: "采集中",
    partial: "部分覆盖",
    interrupted: "采集中断",
    capacity_limited: "容量受限",
  })[s] ||
  s ||
  "未知";
export const severity = (items) =>
  ["FATAL", "ERROR", "WARN", "INFO", "DEBUG"].find((l) =>
    items.some((e) => e.level === l),
  ) || "未知";
