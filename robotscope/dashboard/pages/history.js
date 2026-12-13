import { api } from "../core/api.js";
import { S } from "../core/store.js";
import { ts, duration, fmt, scale } from "../core/metrics.js";
import {
  panel,
  el,
  set,
  field,
  button,
  code,
  note,
  select,
} from "../components/ui.js";
import { table } from "../components/tables.js";
const state = (s) =>
  ({ running: "运行中", stopped: "已停止", interrupted: "意外中断" })[s] || s;
export function history(root, actions) {
  const listBox = panel(root, "运行会话", 12);
  const list = table(
    listBox,
    [
      "会话",
      "开始 / 结束",
      "时长",
      "设备数",
      "样本数",
      "状态",
      "结束原因",
      "警告 / 故障",
      "采样覆盖",
    ],
    { search: "搜索运行会话", limit: 8 },
  );
  const more = button("加载更多会话", () => load(true));
  listBox.append(more);
  const compare = panel(
    root,
    "会话分析与对比",
    12,
    "同一实例的已保存样本 · 逐样本算术均值",
  );
  const a = select("会话 A", [], () => reset()),
    b = select("会话 B", [], () => reset()),
    range = select(
      "统计时间范围",
      [
        ["full", "各自完整会话"],
        ["current", "工具栏接收时间范围"],
      ],
      () => reset(),
    );
  const bar = el("div", "actions"),
    go = button("计算统计", () => analyze(), "primary"),
    status = note(compare, "选择会话后计算全部匹配样本的指标。");
  bar.append(
    field("会话 A", a),
    field("会话 B", b),
    field("统计口径", range),
    go,
  );
  compare.append(bar);
  const results = table(
    compare,
    [
      "会话",
      "设备 / 实例",
      "观测起止",
      "样本数",
      "指标",
      "均值",
      "峰值",
      "有效读数",
    ],
    {
      search: "搜索对比指标",
      limit: 16,
      key: (r) => [r[0], r[1], r[4]].join("/"),
    },
  );
  const commands = panel(root, "离线导出", 12);
  const esc = (s) => "'" + String(s).replaceAll("'", "'\"'\"'") + "'";
  code(
    commands,
    "robotscope/scripts/run export --db " +
      esc(S.status.db || "robotscope/data/history.sqlite") +
      " --session " +
      esc(S.session) +
      " --format report",
  );
  note(
    commands,
    "CSV 和原始 JSON 分别使用 --format csv、--format json，可通过 --output 指定新文件。",
  );
  let items = [],
    disposed = false,
    request = null;
  const ctl = new AbortController();
  function reset() {
    request?.abort();
    go.disabled = false;
    results([]);
    set(status, "点击计算统计以读取所选会话。");
  }
  async function load(append = false) {
    try {
      const previous = items.at(-1),
        params = append
          ? { before_ms: previous.started_ms, before_id: previous.id }
          : {};
      const data = await api(
        "sessions",
        { stats: 1, limit: 24, ...params },
        ctl.signal,
      );
      if (disposed) return;
      items = append ? [...items, ...data] : data;
      list(
        items.map((s) => [
          {
            text: s.id,
            action: async () => {
              await actions.enter("history", s.id);
              actions.navigate("overview");
            },
          },
          ts(s.started_ms) + " / " + ts(s.ended_ms),
          duration(s.ended_ms == null ? null : s.ended_ms - s.started_ms),
          s.devices,
          s.samples,
          state(s.state),
          s.reason,
          fmt(s.warnings, 0) + " / " + fmt(s.incidents, 0),
          ts(s.first) + " – " + ts(s.last),
        ]),
      );
      more.hidden = data.length < 24;
      const beforeA = a.value,
        beforeB = b.value;
      a.replaceChildren(...items.map((s) => new Option(s.id, s.id)));
      b.replaceChildren(
        new Option("单会话分析", ""),
        ...items.map((s) => new Option(s.id, s.id)),
      );
      a.value =
        beforeA ||
        (items.some((s) => s.id === S.session)
          ? S.session
          : items[0]?.id || "");
      b.value = beforeB;
    } catch (e) {
      if (!ctl.signal.aborted) set(status, e.message);
    }
  }
  async function analyze() {
    request?.abort();
    results([]);
    request = new AbortController();
    const signal = request.signal;
    if (!a.value) return;
    go.disabled = true;
    set(status, "正在读取所选会话…");
    const bounds =
      range.value === "current"
        ? {
            from:
              S.mode === "live"
                ? Math.round(S.syncWall - S.range)
                : (S.from ?? S.timeline?.first),
            to: S.mode === "live" ? S.syncWall : (S.to ?? S.timeline?.last),
          }
        : {};
    try {
      const rows = [];
      for (const sid of new Set([a.value, b.value].filter(Boolean))) {
        const groups = await api(
          "summary",
          { session: sid, ...bounds },
          signal,
        );
        for (const g of groups) {
          const first = [
            sid,
            g.device + " / " + g.instance,
            ts(g.first) + " – " + ts(g.last),
            g.count,
          ];
          for (const [k, v] of Object.entries(g.metrics)) {
            const labels = {
              cpu: ["系统 CPU", "%"],
              mem: ["内存使用率", "%"],
              used: ["已用内存", "GiB", 2 ** 30],
              available: ["可用内存", "GiB", 2 ** 30],
              temp: ["最高温区", "°C"],
              rx: ["非回环接收", "KiB/s", 1024],
              tx: ["非回环发送", "KiB/s", 1024],
              rtt: ["心跳 RTT", "ms"],
              collect: ["采集耗时", "ms"],
              drops: ["累计队列丢弃", "个"],
              gpu: ["GPU 驱动", "%"],
              npu: ["NPU 平均核心", "%"],
            };
            const [name, unit, div = 1] = labels[k] || [
              k,
              k.endsWith(" queue_length")
                ? "帧"
                : k.endsWith(" local_dropped")
                  ? "帧，累计计数快照"
                  : k.endsWith("_fps")
                    ? "FPS"
                    : k.endsWith("_ms")
                      ? "ms"
                      : "量纲未知",
            ];
            rows.push([
              ...first,
              name + " (" + unit + ")",
              fmt(v.mean / div, 2),
              fmt(v.max / div, 2),
              v.n,
            ]);
          }
          for (const [level, n] of Object.entries(g.levels))
            rows.push([...first, "事件 " + level, "—", "—", n]);
          const span = g.last - g.first;
          rows.push([
            ...first,
            "故障窗口覆盖观测跨度",
            span > 0 ? fmt((100 * g.window_span_ms) / span) + "%" : "—",
            "—",
            duration(g.window_span_ms),
          ]);
          const all = Object.values(g.windows).reduce((x, y) => x + y, 0);
          rows.push([
            ...first,
            "窗口封存比例（按状态）",
            all ? fmt((100 * (g.windows.complete || 0)) / all) + "%" : "—",
            "—",
            all,
          ]);
        }
      }
      if (!signal.aborted) {
        results(rows);
        set(
          status,
          rows.length
            ? "统计已完成 · 完整扫描所选会话及时间范围 · 空值排除，零值计入"
            : "该范围没有保存的样本",
        );
      }
    } catch (e) {
      if (!signal.aborted) {
        results([]);
        set(status, "请求失败，未保留旧统计 · " + e.message);
      }
    } finally {
      if (!signal.aborted) go.disabled = false;
    }
  }
  load();
  return {
    update() {},
    dispose() {
      disposed = true;
      ctl.abort();
      request?.abort();
    },
  };
}
