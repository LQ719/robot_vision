import { S } from "../core/store.js";
import { el, panel, note, metricHelp, unitName } from "./ui.js";
import { plot } from "./charts.js";
import { fmt, valid, clock } from "../core/metrics.js";
import { shape } from "./profileCharts.js";
import { table } from "./tables.js";

const meta = (k) => S.registry.metrics[k];
function point(root, k, x, n = valid(x) ? 1 : 0, window = "最近有效快照") {
  const m = meta(k);
  const box = el("div", "score"),
    head = el("div", "meta", m.name_zh);
  head.append(metricHelp(k, () => ({ n, window })));
  const value =
    m.unit === "ratio"
      ? fmt(x * 100, 3) + "%"
      : fmt(x, 3) + " " + unitName(m.unit);
  box.append(
    head,
    el(
      "strong",
      valid(x) ? "" : "unavailable",
      valid(x) ? value : "暂无有效样本",
    ),
  );
  root.append(box);
}
function timeline(root, lanes, inspect) {
  const box = panel(
    root,
    "多线程执行时间线",
    12,
    "按同一设备单调时钟对齐 · 最近 480 段 · 色块为探针区间，含等待",
  );
  if (!lanes?.length) {
    note(box, "暂无有效样本");
    return;
  }
  const names = [...new Set(lanes.map((s) => s.process + ":" + s.tid))].slice(
      0,
      24,
    ),
    limit = Math.max(...lanes.map((s) => s.end)) || 1;
  const chart = shape(box, "svg", {
    viewBox: "0 0 1070 " + (names.length * 34 + 45),
    class: "profile-plot threads",
    "aria-label": "线程活动与重叠",
  });
  names.forEach((key, i) => {
    const y = 18 + i * 34;
    shape(chart, "text", { x: 0, y: y + 11 }, key.slice(-17));
    shape(chart, "line", {
      x1: 165,
      y1: y + 8,
      x2: 1040,
      y2: y + 8,
      stroke: "var(--grid)",
    });
  });
  const colors = {
    control: "var(--teal)",
    planning: "var(--purple)",
    ros: "var(--amber)",
  };
  for (const s of lanes) {
    const i = names.indexOf(s.process + ":" + s.tid);
    if (i < 0) continue;
    const key = s.pipeline + "." + s.stage + "_ms",
      label =
        (meta(key)?.name_zh || s.stage) +
        " · " +
        fmt(s.end - s.start, 4) +
        " ms · " +
        "接收 " +
        clock(s.t);
    const node = shape(chart, "rect", {
      x: 165 + (s.start / limit) * 875,
      y: 18 + i * 34,
      width: Math.max(1, ((s.end - s.start) / limit) * 875),
      height: 15,
      rx: 1,
      fill: colors[s.pipeline] || "var(--blue)",
      "data-thread": s.tid,
      "aria-label": label,
    });
    shape(node, "title", {}, label);
    node.onclick = () => inspect(s);
  }
  shape(
    chart,
    "text",
    { x: 0, y: 34 * names.length + 24 },
    "进程实例 / 线程 ID",
  );
  for (let i = 0; i < 5; i++)
    shape(
      chart,
      "text",
      {
        x: 165 + (i * 875) / 4,
        y: 34 * names.length + 24,
        "text-anchor": "middle",
      },
      fmt((i * limit) / 4, 1) + " ms",
    );
}
export function correlations(root, tab, d, charts, inspect, cursor) {
  const resources = d.resources || [],
    last = resources.at(-1),
    clockInfo = last?.clock;
  const m = d.monitor || last?.monitor;
  if (tab === 2 || tab === 5) {
    const box = panel(
      root,
      "时钟质量与测量边界",
      12,
      clockInfo?.synced ? "本端 NTP 已同步" : "跨设备时延不可用",
    );
    note(
      box,
      clockInfo?.synced
        ? "本端时钟偏移 " +
            fmt(clockInfo.offset_ms, 4) +
            " ms · 根距离误差估计 " +
            fmt(clockInfo.error_ms, 3) +
            " ms。跨设备还需对端校时，估计误差取双端之和。"
        : "缺少新鲜的双端同步证据。仅保留同机单调时钟耗时。",
    );
    note(
      box,
      "同消息发布至回调包含中间件与调度。回调等待与 DDS 队列深度缺少端点埋点时不可测。仿真时钟只用于同域数据龄期。",
    );
  }
  const [from, to] = d.window?.length ? d.window : [resources[0]?.t, last?.t];
  const line = (k) =>
    k === d.metric ? d.points.map((p) => [p.t, p.v]) : d.lines?.[k] || [];
  function graph(name, unit, series, span = 6) {
    const box = panel(root, name, span);
    const graph = plot(box, { unit, height: 155 });
    charts.push(graph);
    const items = series.map(([k, points]) => {
      return {
        label: meta(k).name_zh,
        points,
        help: metricHelp(k, () => ({
          n: points.filter(Boolean).length,
          window: "当前图表可见点",
          unit,
        })),
      };
    });
    graph(items, {
      from,
      to,
      axis: d.axis,
      cursor: d.axis === "event" ? null : cursor,
      digits: 4,
      seek: (t) => {
        if (d.points?.length)
          inspect(
            d.points.reduce((a, p) =>
              Math.abs(p.t - t) < Math.abs(a.t - t) ? p : a,
            ),
          );
      },
    });
  }
  const sample = (k, f, scale = 1) => [
    k,
    resources
      .filter((r) => r.t >= from && r.t <= to)
      .map((r) => (valid(r[f]) ? [r.t, r[f] / scale] : null)),
  ];
  if (tab === 7) {
    const box = panel(
      root,
      "监控自身开销",
      12,
      last ? "采集快照 · " + clock(last.received_ms ?? last.t) : "暂无有效样本",
    );
    const cards = el("div", "scores");
    box.append(cards);
    for (const [k, v] of [
      ["agent.cpu_pct", last?.agent_cpu],
      ["agent.rss", last?.rss],
      ["agent.collect_ms", last?.collect],
      ["transport.rtt_ms", last?.rtt],
      ["tracing.write_ms", m?.write_ms],
    ])
      point(cards, k, v);
    note(
      box,
      "CPU 使用率和常驻内存仅统计 Agent 采集进程，CPU 按单核计算。心跳 RTT 为遥测通道往返时间。数据库为上一次批量提交耗时。",
    );
    const perf = panel(
      root,
      "追踪缓冲与丢失",
      12,
      "按生产进程分开计数 · 累计值",
    );
    for (const k of ["depth", "dropped", "drop_rate", "processing_ms"])
      perf.firstChild.append(
        metricHelp("tracing." + k, () => ({
          n: m?.sources?.length || 0,
          window: "最近监控快照",
        })),
      );
    table(
      perf,
      [
        "进程实例",
        "已接收",
        "缓冲区占用 / 容量",
        "生产端丢失",
        "丢失率",
        "接收端丢弃",
        "服务端处理 ms",
      ],
      { empty: "暂无有效样本" },
    )(
      (m?.sources || []).map((s) => [
        s.process,
        s.received,
        fmt(s.depth) + " / " + fmt(s.capacity),
        s.dropped,
        valid(s.dropped) && s.dropped + s.received
          ? fmt((s.dropped * 100) / (s.dropped + s.received), 3) + "%"
          : "—",
        s.receiver_dropped,
        fmt(s.processing_ms, 4),
      ]),
    );
    note(
      perf,
      "持久化队列累计丢失 " +
        fmt(m?.trace_batches_lost) +
        " 批。未接收且未知的事件无法计入生产端丢失率。",
    );
    if (valid(m?.trace_pre_buffered)) {
      note(
        perf,
        "截至所示时刻，服务端本次会话累计暂缓写入 " +
          fmt(m.trace_sampled_out, 0) +
          " 条明细，仍在缓存中 " +
          fmt(m.trace_pre_buffered, 0) +
          " 条。异常触发后累计提交补写 " +
          fmt(m.trace_pre_requeued, 0) +
          " 条，补写不重复计入分钟统计。",
      );
      if (m.trace_pre_evicted || m.trace_recovery_lost)
        note(
          perf,
          "异常窗口可能不完整。缓存容量不足，提前淘汰 " +
            fmt(m.trace_pre_evicted, 0) +
            " 条，补写队列丢失 " +
            fmt(m.trace_recovery_lost, 0) +
            " 批。",
        );
    }
    graph("采集与遥测往返", "ms", [
      sample("agent.collect_ms", "collect"),
      sample("transport.rtt_ms", "rtt"),
    ]);
    graph("采集端 CPU", "%", [sample("agent.cpu_pct", "agent_cpu")]);
    const archive = panel(
      root,
      "按分钟聚合的已接收阶段",
      12,
      "与选择范围相交的整分钟 · 最近 64 组 · 含未保留明细",
    );
    table(
      archive,
      [
        "分钟起点",
        "阶段",
        "进程 / 话题 / 模型 / 批次",
        "样本",
        "均值 ms",
        "最大观测值 ms",
      ],
      { limit: 6, empty: "暂无有效样本", key: (r) => r[0] + r[1].text + r[2] },
    )(
      (d.minutes || []).map((x) => [
        clock(x.minute_ms),
        {
          text: meta(x.metric)?.name_zh || x.metric,
          help: metricHelp(x.metric, () => ({
            n: x.n,
            window: clock(x.minute_ms) + " 起一分钟",
          })),
        },
        [
          x.workload[1].slice(-10),
          x.workload[4],
          x.workload[2]?.slice(0, 8),
          x.workload[5],
        ]
          .filter(Boolean)
          .join(" / "),
        x.n,
        fmt(x.mean_ms, 4),
        fmt(x.max_ms, 4),
      ]),
    );
  }
  if (tab === 4 && d.control) {
    const c = d.control;
    graph(
      "控制周期与目标周期",
      "ms",
      ["control.period_ms", "control.target_period_ms"].map((k) => [
        k,
        line(k),
      ]),
    );
    graph("周期误差 · 保留正负号", "ms", [
      ["control.jitter_ms", line("control.jitter_ms")],
    ]);
    const box = panel(root, "控制实时性与规划重叠", 12, c.cycles + " 个周期");
    note(
      box,
      "执行超过目标周期 " +
        c.execution_overrun +
        " 次 · 最长连续 " +
        c.streak +
        " 次 · 与规划工作线程重叠 " +
        c.overlap +
        " 次。重叠只能说明同时发生。",
    );
    note(
      box,
      c.deadline
        ? "截止期违约 " +
            c.misses +
            " 次，违约率 " +
            fmt((100 * c.misses) / c.deadline) +
            "%"
        : "精确截止期违约率与调度延迟不可测 · 当前定时器缺少绝对截止时间或预期释放时间。",
    );
  }
  if (tab === 5 || tab === 4) {
    graph("CPU、NPU 与时延关联", "%", [
      sample("system.cpu_pct", "cpu"),
      sample("hardware.npu_pct", "npu"),
    ]);
    graph("网络吞吐与时延关联", "KiB/s", [
      sample("transport.rx_Bps", "rx", 1024),
      sample("transport.tx_Bps", "tx", 1024),
    ]);
    if (tab === 5) {
      if (d.queue?.length)
        graph("同帧队列长度", "帧", [["vision.queue_length", d.queue]], 12);
      timeline(root, d.lanes, inspect);
    }
  }
  if (d.sample_limit)
    note(
      panel(root, "采样范围", 12),
      "仅加载最近 320 条快照。请缩小时间范围。",
    );
}
