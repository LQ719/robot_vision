import { S, scope, within } from "../core/store.js";
import { api } from "../core/api.js";
import { names, ts, clock, levelTone, fmt } from "../core/metrics.js";
import {
  el,
  set,
  button,
  select,
  field,
  panel,
  kv,
  drawer,
  raw,
  svg,
  badge,
  levelName,
} from "../components/ui.js";
import { table } from "../components/tables.js";
export function events(root, actions) {
  const dist = panel(root, "事件时间分布", 12, "接收时间 · 当前筛选内已载记录"),
    histogram = svg("svg", {
      viewBox: "0 0 900 46",
      preserveAspectRatio: "none",
      role: "img",
      "aria-label": "各等级事件时间分布",
      class: "event-histogram",
    });
  dist.append(histogram);
  const box = panel(root, "运行事件", 12),
    tools = el("div", "actions");
  box.append(tools);
  const q = el("input");
  q.type = "search";
  q.placeholder = "类型或原始线索";
  const type = el("input");
  type.placeholder = "例如 cpu_high";
  type.setAttribute("list", "event-types");
  const dataList = el("datalist");
  dataList.id = "event-types";
  Object.keys(names).forEach((k) => dataList.append(new Option(names[k], k)));
  box.append(dataList);
  const order = select(
    "时间顺序",
    [
      ["desc", "最新在前"],
      ["asc", "最早在前"],
    ],
    () => reload(),
  );
  const group = select(
    "重复事件",
    [
      ["off", "逐条显示"],
      ["on", "按类型与线索聚合"],
    ],
    () => draw(),
  );
  const relation = select(
    "相对回放时间",
    [
      ["past", "光标及以前"],
      ["future", "光标之后"],
      ["all", "完整所选范围"],
    ],
    () => reload(),
  );
  tools.append(
    field("搜索", q),
    field("事件类型", type),
    field("顺序", order),
    field("聚合", group),
    field("回放范围", relation),
  );
  const rows = table(
    box,
    [
      "接收时间",
      "设备 / 实例",
      "等级",
      "中文名称",
      "原始事件类型",
      "PID",
      "次数",
      "观测详情",
    ],
    { limit: 18, key: (r) => r[7].key },
  );
  const more = button("加载更多事件", () => fetchPage(true)),
    info = el("span", "meta");
  box.append(more, info);
  let data = [],
    current,
    signature = "",
    controller = null,
    timer = 0,
    disposed = false;
  const params = () => {
    const bounds = within();
    if (S.mode === "history") {
      if (relation.value === "past") bounds.to = S.at;
      if (relation.value === "future")
        bounds.from = Math.max(bounds.from ?? 0, S.at + 1);
    }
    return {
      ...scope(),
      ...bounds,
      level: S.level,
      pid: S.pid,
      type: type.value.trim(),
      text: q.value.trim(),
      order: order.value,
    };
  };
  function show(e) {
    drawer(names[e.type] || e.type, (b) => {
      kv(b)([
        ["原始事件类型", e.type],
        ["接收时间", ts(e.at_ms)],
        ["设备 / 实例", e.device + " / " + e.instance],
        ["进程 PID", e.pid],
        ["严重等级", levelName(e.level)],
        ["观测详情", e.detail],
        ["记录编号", e.id + " / " + e.ordinal],
      ]);
      const to = (tab) => {
        document.getElementById("drawer").close();
        actions.jump(e.at_ms, e.device, e.instance, tab);
      };
      b.append(button("查看此刻资源", () => to("overview"), "primary"));
      b.append(
        button("进程与线程", () => {
          S.pid = e.pid ? String(e.pid) : "";
          to("process");
        }),
        button("业务通信", () => to("network")),
        button("链路追踪", () => {
          S.traceFocus = e.trace_id
            ? {
                trace: e.trace_id,
                span: e.span_id,
                t: e.at_ms,
                device: e.device,
                instance: e.instance,
                session: e.session,
              }
            : null;
          to("latency");
        }),
      );
      const hit = S.incidents.find(
        (i) =>
          i.device === e.device &&
          i.instance === e.instance &&
          e.at_ms >= (i.start_ms ?? i.at_ms) &&
          e.at_ms <= (i.end_ms ?? i.at_ms),
      );
      if (hit)
        b.append(
          button("查看关联故障 " + hit.incident_id.slice(0, 12), () => {
            document.getElementById("drawer").close();
            S.openIncident = hit.incident_id;
            actions.jump(e.at_ms, e.device, e.instance, "incidents");
          }),
        );
      raw(b, "原始事件字段", () => e);
    });
  }
  function draw() {
    const merged = new Map(),
      records = new Map(data.map((e) => [e.id + "/" + e.ordinal, e]));
    const p = params();
    if (S.mode === "live" && !S.paused)
      for (const e of S.events) {
        if (
          (p.device && (p.device !== e.device || p.instance !== e.instance)) ||
          (p.level && p.level !== e.level) ||
          (p.pid && +p.pid !== e.pid) ||
          (p.type && p.type !== e.type) ||
          (p.from && e.at_ms < p.from) ||
          (p.text &&
            !(e.type + " " + e.detail)
              .toLowerCase()
              .includes(p.text.toLowerCase()))
        )
          continue;
        records.set(e.id + "/" + e.ordinal, e);
      }
    const displayed = [...records.values()].sort(
      (a, b) =>
        (order.value === "asc" ? 1 : -1) *
        (a.at_ms - b.at_ms || a.id - b.id || a.ordinal - b.ordinal),
    );
    for (const e of displayed) {
      const k =
        group.value === "on"
          ? JSON.stringify([
              e.device,
              e.instance,
              e.pid,
              e.level,
              e.type,
              e.detail,
            ])
          : e.id + "/" + e.ordinal;
      if (merged.has(k)) merged.get(k).n++;
      else merged.set(k, { e, n: 1, k });
    }
    rows(
      [...merged.values()].map(({ e, n, k }) => [
        ts(e.at_ms) +
          (S.mode === "history" && e.at_ms > S.at ? " · 光标后" : ""),
        e.device + " / " + e.instance.slice(0, 8),
        badge(e.level, levelTone(e.level)),
        names[e.type] || e.type,
        e.type,
        e.pid,
        n,
        { text: e.detail || "查看详情", key: k, action: () => show(e) },
      ]),
    );
    set(info, " 已加载 " + data.length + " 条");
    const times = displayed.map((e) => e.at_ms),
      bounds = params(),
      lo = bounds.from ?? Math.min(...times),
      hi = bounds.to ?? Math.max(...times);
    const bins = Array.from({ length: 60 }, () => [0, 0, 0]);
    for (const e of displayed) {
      const i = Math.min(
        59,
        Math.max(0, Math.floor(((e.at_ms - lo) / Math.max(1, hi - lo)) * 60)),
      );
      bins[i][
        e.level === "WARN" ? 1 : ["ERROR", "FATAL"].includes(e.level) ? 2 : 0
      ]++;
    }
    const peak = Math.max(
      1,
      ...bins.map((bucket) => bucket.reduce((a, b) => a + b, 0)),
    );
    const marks = [];
    bins.forEach((b, i) => {
      let y = 46;
      b.forEach((n, j) => {
        if (!n) return;
        const h = (n / peak) * 43;
        y -= h;
        const rect = svg("rect", {
          x: i * 15 + 1,
          y,
          width: 12,
          height: h,
          fill: "var(--" + ["blue", "amber", "red"][j] + ")",
        });
        const title = svg("title");
        title.textContent =
          clock(lo + (i * (hi - lo)) / 60) + " · " + n + " 条";
        rect.append(title);
        marks.push(rect);
      });
    });
    histogram.replaceChildren(...marks);
  }
  async function fetchPage(append = false) {
    controller?.abort();
    controller = new AbortController();
    const signal = controller.signal;
    const cursor = data.at(-1);
    try {
      const p = params(),
        v = await api(
          "events",
          {
            ...p,
            ...(append && cursor
              ? {
                  cursor_id: cursor.id,
                  cursor_ms: cursor.at_ms,
                  cursor_ordinal: cursor.ordinal,
                }
              : {}),
            limit: 100,
          },
          signal,
        );
      if (disposed || signal.aborted) return;
      data = append ? [...data, ...v] : v;
      more.hidden = v.length < 100 || data.length >= 2000;
      draw();
    } catch (e) {
      if (!signal.aborted) {
        draw();
        set(info, "存储查询失败 · " + e.message);
      }
    }
  }
  function reload() {
    clearTimeout(timer);
    timer = setTimeout(() => fetchPage(), 100);
  }
  type.oninput = q.oninput = reload;
  return {
    update(c) {
      current = c;
      if (S.openEvent) {
        const e = S.openEvent;
        S.openEvent = null;
        show(e);
      }
      relation.parentElement.hidden = S.mode !== "history";
      const key = [
        S.version,
        S.mode === "history" ? S.at : S.paused ? S.at : "live",
        S.range,
        S.from,
        S.to,
        S.level,
        S.pid,
        c.events[0]?.id,
        c.events[0]?.ordinal,
      ].join("/");
      if (key !== signature) {
        signature = key;
        reload();
      }
    },
    dispose() {
      disposed = true;
      clearTimeout(timer);
      controller?.abort();
    },
  };
}
