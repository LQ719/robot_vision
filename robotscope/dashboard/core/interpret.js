import {
  continuous,
  fmt,
  valid,
  processAt,
  processKey,
  mib,
} from "./metrics.js";
import { channels, vision } from "./evidence.js";

function values(rows, fn) {
  return rows.map(fn).filter(valid);
}
function median(nums) {
  if (!nums.length) return null;
  const n = [...nums].sort((a, b) => a - b),
    i = Math.floor(n.length / 2);
  return n.length % 2 ? n[i] : (n[i - 1] + n[i]) / 2;
}
function deltaText(n, unit) {
  return valid(n) ? (n > 0 ? "+" : "") + fmt(n, 2) + " " + unit : "不可比较";
}
export function interpret(c) {
  if (!c.last || c.stale)
    return {
      scope: "缺少当前时刻有效样本",
      cpu: "等待设备采样",
      memory: "缺少同一进程的有效观测",
      vision: "缺少同一业务源的有效观测",
      task: "任务状态未采集",
      links: "业务交付未知",
    };
  const rows = c.rows || [];
  let begin = Math.max(0, rows.length - 90);
  for (let i = rows.length - 1; i > begin; i--)
    if (!continuous(rows[i - 1], rows[i])) {
      begin = i;
      break;
    }
  const recent = rows.slice(begin),
    d = c.data || {},
    p = (d.processes || [])
      .filter((x) => valid(x.cpu_pct))
      .sort((a, b) => b.cpu_pct - a.cpu_pct)[0];
  let growing = null;
  for (const v of d.processes || []) {
    if (!valid(v.rss) || v.start_ticks == null) continue;
    const history = [];
    for (let i = recent.length - 1; i >= 0; i--) {
      const prior = processAt(recent[i], processKey(v));
      if (!valid(prior?.rss)) break;
      history.push(prior.rss);
    }
    if (history.length >= 2) {
      const diff = v.rss - history.at(-1);
      if (!growing || diff > growing.diff)
        growing = {
          v,
          diff,
          points: history.length,
          monotone: history.slice(1).every((prev, j) => prev <= history[j]),
        };
    }
  }
  const v = vision(c),
    source = v.topic,
    series = [];
  if (source)
    for (let i = recent.length - 1; i >= 0; i--) {
      const ros = recent[i].data?.ros,
        r = ros?.vision?.[source];
      if (
        !ros?.available ||
        ros.rates?.[source]?.timeout ||
        !r ||
        ros.adapter_id !== d.ros?.adapter_id ||
        r.session !== v.session ||
        r.mission_id !== v.mission_id ||
        r.model !== v.model
      )
        break;
      series.unshift(r);
    }
  const before = series.slice(0, -1),
    delta = (k) => {
      const base = median(values(before, (x) => x[k]));
      return valid(v[k]) && valid(base) ? v[k] - base : null;
    };
  const nav = d.ros?.values?.["/exploration/status"],
    navRate = d.ros?.rates?.["/exploration/status"];
  const navFresh = (ros, rate) =>
    !rate?.timeout &&
    !(
      valid(rate?.age_s) &&
      valid(ros?.timeout_s) &&
      rate.age_s > ros.timeout_s
    );
  const navs = [];
  if (d.ros?.available && nav && navFresh(d.ros, navRate))
    for (let i = recent.length - 1; i >= 0; i--) {
      const r = recent[i].data?.ros,
        n = r?.values?.["/exploration/status"];
      if (
        !r?.available ||
        !navFresh(r, r.rates?.["/exploration/status"]) ||
        r.adapter_id !== d.ros.adapter_id ||
        !n ||
        n.state !== nav.state ||
        n.decision_episode !== nav.decision_episode
      )
        break;
      navs.unshift(n);
    }
  const start = navs[0],
    travel =
      start &&
      valid(nav.distance_m) &&
      valid(start.distance_m) &&
      nav.distance_m >= start.distance_m
        ? nav.distance_m - start.distance_m
        : null;
  const topics = channels(c),
    timeouts = topics.filter((x) => x.r?.timeout).map((x) => x.topic),
    conflicts = topics.filter((x) => x.conflicts.length);
  return {
    scope: recent.length + " 个连续遥测样本 · 同一设备与 Agent 实例",
    cpu: p
      ? p.name +
        " (PID " +
        p.pid +
        ") · " +
        fmt(p.cpu_pct) +
        "% 单核，当前匹配进程中最高"
      : "未取得匹配进程的 CPU",
    memory: growing
      ? growing.v.name +
        " · " +
        growing.points +
        " 次观测 RSS " +
        deltaText(growing.diff / 1048576, "MiB") +
        (growing.monotone && growing.diff > 0 ? " · 窗内单调增长" : "") +
        "；系统可用 " +
        mib(d.system?.mem_available) +
        " MiB"
      : "缺少连续的同启动实例 RSS",
    vision: source
      ? source +
        (v.fps_source === "observer" ? " · 输入 / 结果接收 " : " · 输入 / 输出 ") +
        fmt(v.input_fps) +
        " / " +
        fmt(v.detection_fps) +
        " FPS，推理 " +
        fmt(v.inference_ms) +
        " ms"
      : navs.length && nav.state === "IDLE"
        ? "探索待命，暂无任务视觉结果"
        : navs.length && ["COMPLETED", "INCOMPLETE", "ERROR"].includes(nav.state)
          ? "任务已结束，暂无实时视觉数据"
          : "未收到新鲜的视觉结果",
    accelerator: !valid(d.hardware?.npu?.load_pct)
      ? "未取得可信 NPU 分核负载"
      : fmt(d.hardware.npu.load_pct) +
        "% 平均核心负载 · " +
        (source
          ? "同源推理 P95 " +
            fmt(v.inference_p95_ms) +
            " ms，排队 " +
            fmt(v.queue_wait_ms) +
            " ms"
          : "缺少同期推理与队列测量，无法判断是否受 NPU 限制"),
    compare: before.length
      ? "与此前 " +
        before.length +
        " 次遥测快照中位数比较 · 输出 " +
        deltaText(delta("detection_fps"), "FPS") +
        "，推理 " +
        deltaText(delta("inference_ms"), "ms") +
        "，排队 " +
        deltaText(delta("queue_wait_ms"), "ms")
      : "缺少同一工作负载的连续基线",
    task: navs.length
      ? nav.state +
        " · 同阶段 " +
        navs.length +
        " 次观测，距离变化 " +
        deltaText(travel, "m") +
        "，规划累计 " +
        fmt(nav.plans, 0)
      : "未取得新鲜的任务状态",
    links: !d.ros?.available
      ? "观察器未提供业务快照"
      : (timeouts.length
          ? "本地接收超时 " + timeouts.join("、")
          : "未见已订阅业务话题超时") +
        " · " +
        conflicts.length +
        " 个话题存在端点策略冲突",
    queue: source
      ? "视觉槽 " +
        fmt(v.queue_length, 0) +
        " 帧 · 等待 " +
        fmt(v.queue_wait_ms) +
        " ms · 累计业务跳帧 " +
        fmt(v.local_dropped, 0)
      : "视觉队列未采集",
  };
}
