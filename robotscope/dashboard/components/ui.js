import { S, within } from "../core/store.js";
import { fmt, ts } from "../core/metrics.js";
export const $ = (id) => document.getElementById(id);
export function set(node, value) {
  const v = String(value ?? "—");
  if (node.textContent !== v) {
    if (node.childNodes.length === 1 && node.firstChild.nodeType === 3)
      node.firstChild.data = v;
    else node.textContent = v;
  }
  return node;
}
export function el(tag, cls = "", label) {
  const n = document.createElement(tag);
  if (cls) n.className = cls;
  if (label != null) set(n, label);
  return n;
}
export function svg(tag, attrs = {}) {
  const n = document.createElementNS("http://www.w3.org/2000/svg", tag);
  attr(n, attrs);
  return n;
}
export function attr(n, attrs) {
  for (const [k, v] of Object.entries(attrs))
    if (n.getAttribute(k) !== String(v)) n.setAttribute(k, String(v));
}
const icons = {
  overview: "M3 4h8v7H3z M15 4h6v4h-6z M3 15h8v5H3z M15 12h6v8h-6z",
  process:
    "M7 7h10v10H7z M10 3v4m4-4v4m-4 10v4m4-4v4M3 10h4m-4 4h4m10-4h4m-4 4h4",
  network: "M9 3h6v5H9z M3 16h6v5H3z M15 16h6v5h-6z M12 8v4M6 16v-4h12v4",
  map: "M3 6l6-3 6 3 6-3v15l-6 3-6-3-6 3z M9 3v15m6-12v15",
  exploration: "M12 3l8 17-8-4-8 4z",
  plans: "M4 20l5-12 7 6 5-10",
  vision: "M2 12q10-16 20 0-10 16-20 0z M15 12a3 3 0 1 1-6 0 3 3 0 1 1 6 0",
  hardware: "M5 5h14v14H5z M2 9h3m-3 6h3m14-6h3m-3 6h3",
  reports: "M5 3h9l5 5v13H5z M9 12h6m-6 4h6",
  robot: "M5 8h14v11H5z M12 4v4 M9 12h.2m5.6 0h.2 M9 16h6 M2 11v5m20-5v5",
  collection:
    "M4 6c0-4 16-4 16 0s-16 4-16 0z M4 6v11c0 4 16 4 16 0V6 M4 12c0 4 16 4 16 0",
  history: "M3 10a9 9 0 1 1 2 8M3 5v5h5 M12 7v6l4 2",
  events: "M5 3v18 M10 6h10m-10 6h7m-7 6h10 M3 6h4m-4 6h4m-4 6h4",
  incidents: "M12 3 2 20h20L12 3z M12 9v5m0 3h.01",
  pulse: "M2 12h5l3-8 4 16 3-8h5",
  menu: "M3 5h18M3 12h18M3 19h18",
  arrow: "m9 6 6 6-6 6",
  time: "M12 3a9 9 0 1 0 .01 0 M12 7v6l4 2",
  memory: "M3 7h18v10H3z M6 17v3m4-3v3m4-3v3m4-3v3M7 10v4m4-4v4m4-4v4",
  temp: "M10 14V5a2 2 0 0 1 4 0v9a4 4 0 1 1-4 0z M12 8v8",
  disk: "M5 5h14l3 11v3H2v-3L5 5z M3 14h18m-5 3h2",
  radar: "M12 3a9 9 0 1 0 9 9 M12 7a5 5 0 1 0 5 5 M12 12l8-8",
  filter: "M3 5h18l-7 8v5l-4 2v-7z",
  expand: "M3 5h18v14H3z M9 5v14",
  copy: "M8 8h12v13H8z M5 16H3V3h12v2",
};
export function icon(name) {
  const s = svg("svg", {
    viewBox: "0 0 24 24",
    class: "icon",
    "aria-hidden": "true",
    fill: "none",
    "stroke-width": 1.65,
    stroke: "currentColor",
    "stroke-linejoin": "round",
    "stroke-linecap": "round",
  });
  s.append(svg("path", { d: icons[name] || icons.pulse }));
  return s;
}
export function button(label, fn, cls = "") {
  const n = el("button", cls, label);
  n.type = "button";
  n.addEventListener("click", fn);
  return n;
}
export const emit = (type, detail) =>
  document.dispatchEvent(new CustomEvent("rs-" + type, { detail }));
export function select(label, options, change) {
  const n = el("select");
  n.setAttribute("aria-label", label);
  for (const [v, t] of options) n.add(new Option(t, v));
  n.onchange = () => change(n.value);
  return n;
}
export function field(label, control) {
  const n = el("label", "field");
  n.append(el("span", "", label), control);
  return n;
}
export function panel(parent, title, span = 6, sub = "") {
  const n = el("section", "panel span-" + span),
    head = el("div", "panel-head");
  head.append(el("h2", "", title));
  if (sub) head.append(el("span", "meta", sub));
  n.append(head);
  parent.append(n);
  return n;
}
export function badge(label, tone = "muted") {
  return { text: levelName(label), tone };
}
export function kv(parent) {
  const dl = el("dl", "kv"),
    cells = new Map();
  parent.append(dl);
  return (pairs) => {
    const keep = new Set();
    for (const [k, v] of pairs) {
      keep.add(k);
      let cellsForKey = cells.get(k);
      if (!cellsForKey) {
        cellsForKey = [el("dt", "", k), el("dd")];
        cells.set(k, cellsForKey);
        dl.append(...cellsForKey);
      }
      set(cellsForKey[1], v);
      cellsForKey[1].title = v ?? "";
    }
    for (const [k, ns] of cells)
      if (!keep.has(k)) {
        ns.forEach((n) => n.remove());
        cells.delete(k);
      }
  };
}
export function note(parent, text) {
  const n = el("p", "note", text);
  parent.append(n);
  return n;
}
export function copy(text) {
  navigator.clipboard
    .writeText(String(text))
    .then(() => emit("notice", "已复制"))
    .catch(() => emit("notice", "复制失败，请选中文字复制"));
}
export function code(parent, value) {
  const row = el("div", "command"),
    n = el("code", "", value);
  row.append(
    n,
    button("复制", () => copy(value)),
  );
  parent.append(row);
}
let drawerCleanup = null;
export function drawer(title, build) {
  const dlg = $("drawer");
  if (drawerCleanup) drawerCleanup();
  set($("drawer-title"), title);
  const body = $("drawer-body");
  body.replaceChildren();
  const cleanup = build(body);
  drawerCleanup = typeof cleanup === "function" ? cleanup : null;
  if (!dlg.open) dlg.showModal();
  dlg.scrollTop = 0;
  dlg.onclose = () => {
    if (dlg.open) return;
    if (drawerCleanup) drawerCleanup();
    drawerCleanup = null;
    body.replaceChildren();
  };
}
export function raw(parent, title, get) {
  const box = el("details", "raw"),
    pre = el("pre"),
    actions = el("div", "actions");
  box.append(el("summary", "", title), actions, pre);
  actions.append(
    button("复制原始数据", () => copy(JSON.stringify(get(), null, 2))),
  );
  box.ontoggle = () => {
    if (box.open) set(pre, JSON.stringify(get(), null, 2));
    else set(pre, "");
  };
  parent.append(box);
  return () => {
    if (box.open) set(pre, JSON.stringify(get(), null, 2));
  };
}
export function cards(parent, specs) {
  const n = el("div", "kpis span-12");
  parent.append(n);
  const items = specs.map(([label, name, tone, action]) => {
    const card = el(action ? "button" : "div", "kpi " + tone);
    if (action) {
      card.onclick = action;
      card.setAttribute("aria-label", label);
    }
    const head = el("span", "kpi-head"),
      value = el("strong"),
      unit = el("small"),
      line = el("div", "number"),
      info = el("span", "kpi-foot"),
      spark = svg("svg", {
        viewBox: "0 0 60 21",
        class: "spark",
        "aria-hidden": "true",
      }),
      path = svg("path", {
        fill: "none",
        stroke: "currentColor",
        "stroke-width": 1.6,
      });
    spark.append(path);
    head.append(icon(name), el("span", "", label));
    const mid = {
      监控进程: "process.processes",
      线程总数: "process.threads",
      "CPU 最高": "process.cpu_pct",
      "RSS 最大": "process.rss",
      "FD 总数": "process.fd",
      "接口 RX": "transport.rx_Bps",
      "接口 TX": "transport.tx_Bps",
      "遥测 RTT": "transport.rtt_ms",
      采样抖动: "agent.jitter_ms",
      "重连 / 发送错误": "agent.reconnects",
      "队列 / 丢弃": "agent.queue_dropped",
      "系统 CPU": "system.cpu_pct",
      内存使用: "system.mem_pct",
      "NPU 平均核心负载": "hardware.npu_pct",
      最高温度: "hardware.temperature",
      非回环吞吐: "transport.rx_Bps",
      "心跳 RTT": "transport.rtt_ms",
    }[label];
    if (mid)
      head.append(
        metricHelp(
          mid,
          () => ({
            ...(["接口 RX", "接口 TX"].includes(label)
              ? {
                  source: info.textContent + " · /proc/net/dev",
                  meaning:
                    info.textContent +
                    "的" +
                    (label === "接口 RX" ? "接收" : "发送") +
                    "字节速率，未换算为链路利用率",
                  formula:
                    "所选接口字节增量 / 实际单调时间间隔，按 1024 换算显示单位",
                  unit: unit.textContent || "B/s",
                }
              : label === "非回环吞吐"
                ? {
                    source: "非回环接口 · /proc/net/dev",
                    meaning:
                      "非回环接口双向吞吐，含虚拟接口。不能代表链路利用率。",
                    formula: "接收与发送字节速率之和 / 1024",
                    unit: "KiB/s",
                  }
                : {}),
            window: "当前采样",
            n: /[0-9]/.test(value.textContent) ? 1 : 0,
          }),
          ["非回环吞吐", "接口 RX", "接口 TX"].includes(label) ? label : "",
        ),
      );
    line.append(value, unit, spark);
    card.append(head, line, info);
    n.append(card);
    return { card, value, unit, info, path, spark };
  });
  return (vals) =>
    items.forEach(({ card, value, unit, info, path, spark }, i) => {
      const [v, u, sub, points = [], title = ""] = vals[i] || [];
      set(value, v);
      set(unit, u || "");
      set(info, sub || "暂无有效样本");
      card.title = title || sub || "";
      const ns = points.filter(Number.isFinite);
      spark.style.visibility = ns.length > 1 ? "visible" : "hidden";
      if (ns.length > 1) {
        const lo = Math.min(...ns),
          span = Math.max(...ns) - lo || 1;
        let pen = false,
          d = "";
        points.forEach((x, j) => {
          if (!Number.isFinite(x)) {
            pen = false;
            return;
          }
          d +=
            (pen ? "L" : "M") +
            fmtSvg((j * 58) / (points.length - 1)) +
            "," +
            fmtSvg(19 - ((x - lo) / span) * 16);
          pen = true;
        });
        attr(path, { d });
      }
    });
}
const fmtSvg = (n) => n.toFixed(1);
export function ranks(parent) {
  const n = el("div", "ranks");
  parent.append(n);
  let last = "";
  return (rows, unit = "") => {
    const key = JSON.stringify([rows, unit]);
    if (key === last) return;
    last = key;
    const highest = Math.max(
      1,
      ...rows.map((r) => (Number.isFinite(r[1]) ? r[1] : 0)),
    );
    const max = unit === "%" ? Math.ceil(highest / 100) * 100 : highest;
    const nodes = rows.map(([label, value]) => {
      const line = el("div", "rank"),
        meter = el("progress");
      meter.max = max;
      if (Number.isFinite(value)) meter.value = value;
      else meter.hidden = true;
      line.append(
        el("span", "truncate", label),
        meter,
        el("b", "", fmt(value) + " " + unit),
      );
      line.title = label + " · 满刻度 " + fmt(max) + " " + unit;
      return line;
    });
    n.replaceChildren(
      ...(nodes.length ? nodes : [el("p", "note", "暂无可比较的观测值")]),
    );
  };
}

export const levelName = (code) =>
  ({ INFO: "信息", WARN: "警告", ERROR: "错误", FATAL: "严重", DEBUG: "调试" })[
    code
  ] || code;
export const unitName = (u) =>
  ({ ratio: "比例", count: "次", "% stall": "%" })[u] || u;
export function metricHelp(mid, context = () => ({}), label = "") {
  const def = S.registry?.metrics[mid];
  if (!def) return el("span");
  const name = label || def.name_zh;
  const help = el("span", "metric-help", "?");
  help.tabIndex = 0;
  help.setAttribute("role", "button");
  help.setAttribute("aria-label", name + " 指标说明");
  help.title = "查看" + name + "的统计口径";
  const show = (e) => {
    e.stopPropagation();
    const c = context() || {},
      range = c.range || within();
    drawer(name + " · 指标说明", (body) => {
      const box = panel(
        body,
        c.source ? name : def.name_zh,
        12,
        c.source || mid,
      );
      kv(box)([
        ["含义", c.meaning || def.source_zh + "记录的" + def.name_zh],
        ["计算公式", c.formula || def.formula],
        ["单位", unitName(c.unit || def.unit)],
        [
          "数据来源",
          c.source ||
            def.source_zh +
              " · " +
              {
                snapshot: "周期快照",
                per_frame: "逐帧",
                per_plan: "规划任务",
                per_cycle: "控制周期",
                per_message: "逐消息",
                per_command: "逐命令",
              }[def.sampling],
        ],
        [
          "统计窗口",
          c.window ||
            (range.from ? ts(range.from) : "会话开始") +
              " 至 " +
              (range.to ? ts(range.to) : "会话结束"),
        ],
        ["有效样本数量", c.n ?? "暂无有效样本"],
        [
          "配置预算",
          c.budget != null
            ? fmt(c.budget, 3) + " ms"
            : "未配置，不判断是否超限",
        ],
        ["可能原因", def.cause],
        ["建议检查", def.module],
        ["优化方向", def.advice],
      ]);
      note(
        box,
        "P50、P95、P99 分别对应第 50、95、99 百分位。CPU 负责通用计算，GPU 处理图形或并行计算，NPU 加速神经网络。ROS 2 是机器人操作系统第二代，DDS 是其常用的数据分发中间件。Trace ID 标识一次链路，Span 表示其中一段操作。",
      );
    });
  };
  help.onclick = show;
  help.onkeydown = (e) => {
    if (["Enter", " "].includes(e.key)) {
      e.preventDefault();
      show(e);
    }
  };
  return help;
}
