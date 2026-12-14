import { correlations } from "../components/correlation.js";
import { waterfall } from "../components/waterfall.js";
import { plot } from "../components/charts.js";
import { api } from "../core/api.js";
import { S, scope, within } from "../core/store.js";
import { fmt, clock, valid, ts, exceeds } from "../core/metrics.js";
import {
  el,
  button,
  select,
  field,
  panel,
  metricHelp,
  note,
  unitName,
} from "../components/ui.js";
import { table } from "../components/tables.js";
import { distribution } from "../components/profileCharts.js";

const tabs = [
  "时延总览",
  "视觉推理时延",
  "ROS 2 通信时延",
  "运动规划时延",
  "控制实时性",
  "系统调度分析",
  "链路追踪",
  "监控自身开销",
];
const views = [
  "",
  "vision,preview,fusion",
  "ros",
  "planning",
  "control,actuation",
];
const pipes = {
  vision: "视觉",
  preview: "预览",
  fusion: "融合",
  ros: "ROS 2",
  planning: "规划",
  control: "控制",
  actuation: "执行反馈",
};
const empty = "暂无有效样本";
const title = (k) => S.registry.metrics[k]?.name_zh || k;
const unit = (k) => unitName(S.registry.metrics[k]?.unit);
const pct = (n) => (valid(n) ? fmt(n * 100, 2) + "%" : "—");
const label = (g) =>
  [
    pipes[g.pipeline],
    g.topic,
    g.backend?.toUpperCase(),
    String(g.model || "").slice(0, 8),
    g.process.slice(-9),
    g.run?.split("/").slice(-2).join("/"),
  ]
    .filter(Boolean)
    .join(" · ");
const context = (s, d) => ({
  n: s.n,
  budget: s.budget_ms,
  window:
    d.axis === "event"
      ? d.window.map((t) => fmt(t / 1000, 4) + " s").join(" 至 ") +
        " · 设备单调时间"
      : d.window.map(ts).join(" 至 ") + " · 接收时间",
});
function score(root, d, s) {
  const line = el("div", "span-12 scores"),
    mid = d.metric;
  const item = (name, value, formula, u = unit(mid), accent = "") => {
    const box = el("div", "score " + accent),
      head = el("div", "meta", name);
    head.append(
      metricHelp(
        mid,
        () => ({
          ...context(s, d),
          formula,
          unit: u || "个",
          meaning: name + " · " + title(mid),
        }),
        name,
      ),
    );
    box.append(
      head,
      el("strong", "", value),
      el(
        "small",
        "",
        value === "—" || value === "未配置" || value.endsWith("%") ? "" : u,
      ),
    );
    line.append(box);
  };
  item(
    "均值",
    fmt(s.mean, 3),
    "所有有效值之和 / 有效样本数",
    unit(mid),
    "primary",
  );
  item(
    "时延预算",
    s.budget_ms == null ? "未配置" : fmt(s.budget_ms, 3),
    "采集会话业务配置或明确指定的回放预算。控制执行默认采用实测配置周期。",
    "ms",
  );
  for (const q of [50, 95, 99])
    item(
      "P" + q,
      fmt(s.percentiles[q], 3),
      "升序第 ⌈有效样本数 × " + q + "%⌉ 个值",
    );
  item("最大观测值", fmt(s.max, 3), "有效样本最大值，仅对当前窗口有效");
  item(
    "超限率",
    pct(s.deadline_miss_rate),
    mid === "control.jitter_ms"
      ? "周期误差绝对值超出所配预算的样本数 / 有效样本数。"
      : "严格超出所配预算的样本数 / 有效样本数。精确截止期另计。",
    "比例",
    s.deadline_miss_rate ? "risk" : "",
  );
  item("有效样本", fmt(s.n, 0), "去重后具有有效数值的事件数", "个");
  root.append(line);
}
function health(root, d, choose) {
  const box = panel(
    root,
    "各链路健康状态",
    12,
    "按进程、模型、运行批次和话题隔离 · 点击链路切换",
  );
  const rows = d.groups.map((g) => {
    const k = g.primary,
      s = g.stats[k],
      b = s.budget_ms;
    return [
      { text: label(g), action: () => choose(g.id, k) },
      { text: title(k), help: metricHelp(k, () => context(s, d)) },
      s.n,
      fmt(s.percentiles[50], 3),
      fmt(s.percentiles[95], 3),
      fmt(s.percentiles[99], 3),
      fmt(s.max, 3),
      fmt(b, 3),
      pct(s.deadline_miss_rate),
      {
        text:
          b == null
            ? "预算未配置"
            : s.deadline_miss_rate > 0
              ? "存在超限"
              : "预算内",
        tone: b == null ? "muted" : s.deadline_miss_rate > 0 ? "warn" : "ok",
      },
    ];
  });
  table(
    box,
    [
      "链路 / 实例",
      "核心指标 · ms",
      "样本",
      "P50",
      "P95",
      "P99",
      "最大观测值",
      "预算",
      "超限率",
      "状态",
    ],
    { limit: 6, key: (r) => r[0].text },
  )(rows);
}
function slow(root, d, s, inspect) {
  const box = panel(
    root,
    "慢帧与异常任务",
    6,
    "超预算或位于 P95 及以上 · 最多 50 条",
  );
  table(
    box,
    ["接收时刻", "序号", "Trace ID", "观测值 · " + unit(d.metric), "判据"],
    { limit: 5, key: (r) => r[2].text + r[1] },
  )(
    d.tail.map((p) => [
      clock(p.received_ms ?? p.t),
      p.seq,
      { text: p.trace.slice(-14), action: () => inspect(p) },
      fmt(p.v, 3),
      exceeds(d.metric, p.v, s.budget_ms) ? "超预算" : "分布尾部",
    ]),
  );
}
function breakdown(root, g, d, choose) {
  const box = panel(
    root,
    pipes[g.pipeline] + "指标明细",
    12,
    "点击指标查看分布 · 缺失观测保留为空",
  );
  table(
    box,
    [
      "指标",
      "单位",
      "有效样本",
      "缺失",
      "均值",
      "标准差",
      "P50",
      "P95",
      "P99",
      "最大观测值",
    ],
    { limit: 10, key: (r) => r[0].text },
  )(
    Object.entries(g.stats).map(([k, s]) => [
      {
        text: title(k),
        action: () => choose(g.id, k),
        help: metricHelp(k, () => context(s, d)),
      },
      unit(k),
      s.n,
      s.missing,
      ...[
        s.mean,
        s.stddev,
        s.percentiles[50],
        s.percentiles[95],
        s.percentiles[99],
        s.max,
      ].map((x) => fmt(x, 3)),
    ]),
  );
}
export function latency(root, actions) {
  const bar = el("div", "tabs span-12 latency-tabs"),
    controls = el("div", "span-12 profile-controls"),
    body = el("div", "grid span-12 profile-view");
  root.append(bar, controls, body);
  let external = S.traceFocus;
  S.traceFocus = null;
  if (
    external &&
    (external.device !== S.device ||
      external.instance !== S.instance ||
      external.session !== S.session)
  )
    external = null;
  let tab = external ? 6 : 0,
    group = "",
    metric = "",
    lastKey = "",
    pending,
    disposed = false,
    data,
    latest;
  let charts = [],
    zoomRange,
    comparison,
    traceReq,
    focusBox,
    focusPoint,
    filterMode = "tail",
    traceInput = "";
  function release() {
    charts.forEach((c) => c.dispose());
    charts = [];
  }
  function inspect(p, scroll = true) {
    if (!p || !focusBox) return;
    focusPoint = p;
    traceReq?.abort();
    const req = (traceReq = new AbortController());
    focusBox.hidden = false;
    focusBox.replaceChildren(el("p", "note", "正在查询关联链路…"));
    const read = (trace) =>
      api(
        "traces",
        {
          ...scope(),
          trace,
          linked: 1,
          ...(trace === p.trace ? { evidence: 1, span: p.span } : {}),
        },
        req.signal,
      );
    const normal = data.normal;
    Promise.all([
      read(p.trace),
      normal && normal.trace !== p.trace ? read(normal.trace) : null,
    ])
      .then(([result, reference]) => {
        if (disposed || req !== traceReq) return;
        focusBox.replaceChildren();
        waterfall(focusBox, p, result, reference, data, actions);
        if (scroll)
          focusBox.scrollIntoView({ block: "start", behavior: "instant" });
      })
      .catch((e) => {
        if (!disposed && req === traceReq && e.name !== "AbortError")
          focusBox.textContent = "链路查询失败 · " + e.message;
      });
  }
  function trend(d, s) {
    const box = panel(
      body,
      "时延趋势",
      12,
      d.axis === "event"
        ? "业务起点 · 同实例单调时间（秒） · 仅在接收选区内缩放，未映射到跨设备墙钟"
        : "接收时刻 · 无法重建业务时序",
    );
    box.classList.add("profile-trend");
    const tools = el("div", "profile-actions");
    box.append(tools);
    const graph = plot(box, { unit: unit(d.metric), height: 185, area: true });
    charts.push(graph);
    const from = zoomRange?.from ?? d.window[0],
      to = zoomRange?.to ?? d.window[1];
    function zoom(t, factor) {
      if (factor === 1) zoomRange = null;
      else if (to > from) {
        const width = Math.max(1, Math.round((to - from) * factor)),
          left = Math.round(t - (t - from) * factor);
        zoomRange = { from: left, to: left + width };
      }
      lastKey = "";
      traceReq?.abort();
      focusPoint = null;
      load();
    }
    const choices = Object.keys(d.lines);
    if (comparison == null)
      comparison = choices.includes("vision.inference_ms")
        ? "vision.inference_ms"
        : "";
    if (!choices.includes(comparison)) comparison = "";
    const multi = select(
      "对照指标",
      [["", "不叠加"], ...choices.map((k) => [k, title(k)])],
      (v) => {
        comparison = v;
        paint();
      },
    );
    multi.value = comparison;
    const filter = select(
      "异常筛选",
      [
        ["tail", "尾部与超限"],
        ["budget", "仅超预算"],
        ["none", "隐藏标记"],
      ],
      (v) => {
        filterMode = v;
        paint();
      },
    );
    filter.value = filterMode;
    tools.append(
      field("对照指标", multi),
      field("异常筛选", filter),
      button("放大", () => zoom((from + to) / 2, 0.5)),
      button("缩小", () => zoom((from + to) / 2, 2)),
      button("重置缩放", () => zoom(0, 1)),
      el(
        "span",
        "meta",
        d.axis === "event"
          ? fmt(from / 1000, 4) + " 至 " + fmt(to / 1000, 4) + " s"
          : ts(from) + " 至 " + clock(to),
      ),
    );
    function paint() {
      const lines = [
        {
          label: title(d.metric),
          help: metricHelp(d.metric, () => context(s, d)),
          points: d.points.map((p) => [p.t, p.v]),
        },
      ];
      if (d.lines[comparison])
        lines.push({
          label: title(comparison),
          help: metricHelp(comparison, () =>
            context(
              d.groups.find((x) => x.id === d.group).stats[comparison],
              d,
            ),
          ),
          points: d.lines[comparison],
        });
      if (valid(s.budget_ms))
        lines.push({
          label: "时延预算",
          points: [
            [from, s.budget_ms],
            [to, s.budget_ms],
          ],
          dashed: true,
          color: "var(--amber)",
        });
      if (d.metric === "control.jitter_ms" && valid(s.budget_ms))
        lines.push({
          label: "周期误差下限",
          points: [
            [from, -s.budget_ms],
            [to, -s.budget_ms],
          ],
          dashed: true,
          color: "var(--amber)",
        });
      const highlights = d.tail
        .filter(
          (p) =>
            filter.value === "tail" ||
            (filter.value === "budget" && exceeds(d.metric, p.v, s.budget_ms)),
        )
        .map((p) => ({
          ...p,
          color: exceeds(d.metric, p.v, s.budget_ms)
            ? "var(--red)"
            : "var(--amber)",
          label:
            "序号 " +
            p.seq +
            " · " +
            fmt(p.v, 3) +
            " " +
            unit(d.metric) +
            " · 查看链路",
        }));
      graph(lines, {
        from,
        to,
        axis: d.axis,
        cursor: d.axis === "event" ? null : latest.time,
        highlights,
        zoom,
        digits: 3,
        pick: inspect,
        seek: (t) =>
          inspect(
            d.points.reduce((a, p) =>
              Math.abs(p.t - t) < Math.abs(a.t - t) ? p : a,
            ),
          ),
      });
    }
    paint();
  }
  const buttons = tabs.map((label, i) =>
    button(label, () => {
      tab = i;
      choose("", "");
    }),
  );
  bar.append(...buttons);
  function choose(id, k) {
    if (group !== id || metric !== k) comparison = null;
    group = id;
    metric = k;
    zoomRange = null;
    lastKey = "";
    traceReq?.abort();
    focusPoint = null;
    load();
  }
  function draw(d) {
    release();
    data = d;
    const g = d.groups.find((x) => x.id === d.group),
      mid = d.metric,
      s = g?.stats[mid];
    const editor = controls.querySelector("input:focus");
    controls.replaceChildren();
    body.replaceChildren();
    if (tab === 7) {
      if (latest.live && !S.paused && S.status.storage) {
        const a = S.status.storage;
        d.monitor = {
          sources:
            (a.trace || []).filter?.(
              (x) => x.device === S.device && x.instance === S.instance,
            ) || [],
          write_ms: a.last_write_ms,
          trace_batches_lost: a.trace_batches_lost,
          trace_sampled_out: a.trace_sampled_out,
          trace_pre_buffered: a.trace_pre_buffered,
          trace_pre_evicted: a.trace_pre_evicted,
          trace_pre_requeued: a.trace_pre_requeued,
          trace_recovery_lost: a.trace_recovery_lost,
        };
      }
      correlations(body, tab, d, charts, inspect, latest.time);
      return;
    }
    if (!s) {
      if (d.axis === "unavailable") {
        note(panel(body, tabs[tab], 12), d.reason + " · 跨设备时延不可用。");
        return;
      }
      if ([2, 5].includes(tab))
        correlations(body, tab, d, charts, inspect, latest.time);
      const box = panel(body, tabs[tab], 12);
      note(box, empty);
      note(
        box,
        "请核对所选设备、时间范围与逐事件追踪开关。快照不能用于还原逐帧时延。",
      );
      if (tab === 6) note(box, "链路不完整");
      return;
    }
    const gs = select(
      "分析对象",
      d.groups
        .filter(
          (x) => !views[tab] || views[tab].split(",").includes(x.pipeline),
        )
        .map((x) => [x.id, label(x)]),
      (v) => choose(v, ""),
    );
    gs.value = g.id;
    const ms = select(
      "分析指标",
      Object.entries(g.stats)
        .filter(([, x]) => x.n)
        .map(([k]) => [k, title(k) + " · " + unit(k)]),
      (k) => choose(g.id, k),
    );
    ms.value = mid;
    controls.append(
      field("分析对象", gs),
      field("分析指标", ms),
      metricHelp(mid, () => context(s, d)),
    );
    const q = d.integrity,
      losses = q?.losses;
    const limited =
      q?.incomplete ||
      q?.unknown ||
      (losses &&
        Object.entries(losses).some(([k, v]) => k !== "as_of_ms" && v > 0));
    const message = [
      q
        ? "窗口内关系完整 " +
          q.complete +
          "/" +
          q.traces +
          " · 不完整 " +
          q.incomplete +
          " · 未知 " +
          q.unknown
        : "",
      losses?.as_of_ms
        ? "截至最近快照累计丢失 · 探针 " +
          (losses.producer_spans ?? "未知") +
          " 段 · 转发丢弃 " +
          (losses.agent_frames ?? "未知") +
          " 帧 · 通道缺口 " +
          (losses.transport_frames ?? "未知") +
          " 帧 · 接收器 " +
          (losses.receiver_frames ?? "未知") +
          " 帧 · 写库 " +
          (losses.storage_batches ?? "未知") +
          " 批"
        : "无同期丢失计数",
      limited ? "有缺失或窗口截断，分位数仅描述有效阶段" : "",
      s.n < 100 ? "样本量不足，分位数可信度有限" : "近秩法 · 接收时间窗口",
      d.truncated ? "窗口已截取，请缩小时间范围" : "",
      d.override ? "使用指定回放预算" : "",
      d.detail_every > 1 ? "抽样明细含异常加采，不能代表全量分布" : "",
      g.ros_detail_ms
        ? "该话题平时每 " +
          g.ros_detail_ms +
          " ms 保留一条回调，异常窗口加采。分位数仅基于留存明细，汇总见监控自身开销。"
        : "",
      latest?.live && latest.stale ? "设备数据已过期" : "",
    ]
      .filter(Boolean)
      .join(" · ");
    controls.append(
      el(
        "span",
        s.n < 100 || d.truncated || limited ? "profile-warn" : "meta",
        message,
      ),
    );
    if (tab === 1 && valid(g.rates?.["vision.deadline_miss_rate"])) {
      const e2e = g.stats["vision.local_e2e_ms"];
      const info = el(
        "span",
        "meta",
        "视觉相对截止期违约率 " + pct(g.rates["vision.deadline_miss_rate"]),
      );
      info.append(
        metricHelp("vision.deadline_miss_rate", () => ({
          ...context(e2e, d),
          formula: "本机端到端时延超过配置的相对截止预算的帧数 / 已测帧数",
        })),
      );
      controls.append(info);
    }
    score(body, d, s);
    trend(d, s);
    if (tab === 6) {
      const input = el("input");
      input.setAttribute("aria-label", "Trace ID");
      input.placeholder = "输入完整 Trace ID";
      input.maxLength = 160;
      input.value = traceInput;
      input.oninput = () => {
        traceInput = input.value;
      };
      const find = () => {
        const trace = input.value.trim();
        if (trace)
          inspect(d.points.find((p) => p.trace === trace) || { trace });
      };
      input.onkeydown = (e) => {
        if (e.key === "Enter") find();
      };
      controls.append(input, button("查询链路", find));
      if (editor) {
        input.focus({ preventScroll: true });
        input.setSelectionRange(editor.selectionStart, editor.selectionEnd);
      }
    }
    const existing = focusBox;
    focusBox = existing || el("div", "grid span-12 trace-focus");
    if (!focusPoint) {
      focusBox.hidden = true;
      focusBox.replaceChildren();
    }
    body.append(focusBox);
    if (tab === 6 && !focusPoint) {
      const found =
        external &&
        (d.points.find(
          (p) => p.trace === external.trace && p.span === external.span,
        ) ||
          external);
      inspect(found || d.tail[0], !!external);
      external = null;
    }
    if ([2, 4, 5].includes(tab))
      correlations(body, tab, d, charts, inspect, latest.time);
    distribution(
      panel(
        body,
        "直方图与累积分布",
        6,
        "最小值 " +
          fmt(s.min, 3) +
          " · 标准差 " +
          fmt(s.stddev, 3) +
          " " +
          unit(mid),
      ),
      s,
      unit(mid),
    );
    slow(body, d, s, inspect);
    if (tab === 0) health(body, d, choose);
    else breakdown(body, g, d, choose);
  }
  async function load() {
    if (disposed || document.hidden || !latest) return;
    if (!S.session || !S.device || !S.instance) {
      body.replaceChildren(
        el("p", "note span-12", "暂无有效样本 · 请先选择设备和实例"),
      );
      return;
    }
    buttons.forEach((b, i) =>
      b.setAttribute("aria-selected", String(i === tab)),
    );
    const bounds = within();
    if (zoomRange)
      Object.assign(bounds, {
        event_from: zoomRange.from,
        event_to: zoomRange.to,
      });
    const args = {
      ...scope(),
      ...bounds,
      axis: tab === 7 ? "received" : "event",
      group,
      metric,
      view: views[tab],
      context: { 2: "ros", 4: "control", 5: "resource", 7: "monitor" }[tab],
    };
    const key = zoomRange
      ? JSON.stringify(args)
      : JSON.stringify({
          ...args,
          from: latest.live ? S.range : bounds.from,
          to:
            latest.live && !S.paused ? Math.floor(bounds.to / 2000) : bounds.to,
          tab,
        });
    if (lastKey === key) {
      for (const c of charts)
        c.cursor(data?.axis === "event" ? null : latest.time);
      return;
    }
    if (
      lastKey &&
      pending &&
      !pending.signal.aborted &&
      latest.live &&
      !S.paused
    )
      return;
    if (!lastKey || !data) {
      release();
      controls.replaceChildren();
      body.replaceChildren(el("p", "note span-12", "正在读取追踪数据…"));
    }
    lastKey = key;
    pending?.abort();
    const req = (pending = new AbortController());
    try {
      const d = await api("profile", args, req.signal);
      if (!disposed && pending === req) draw(d);
    } catch (e) {
      if (e.name !== "AbortError" && pending === req)
        body.replaceChildren(
          el("p", "note span-12", "时延查询失败 · " + e.message),
        );
    } finally {
      if (pending === req) pending = null;
    }
  }
  return {
    update(c) {
      latest = c;
      load();
    },
    dispose() {
      disposed = true;
      pending?.abort();
      traceReq?.abort();
      release();
    },
  };
}
