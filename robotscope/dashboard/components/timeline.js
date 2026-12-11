import { S } from "../core/store.js";
import { clock, ts, duration, fmt } from "../core/metrics.js";
import { $, attr, el, button, select, field, svg, set } from "./ui.js";

export function controller({ seek, step, toggle, speed, custom }) {
  const root = $("replay"),
    bar = el("div", "actions"),
    play = button("播放", toggle, "primary");
  const slider = el("input");
  slider.type = "range";
  slider.step = 1;
  slider.setAttribute("aria-label", "遥测回放时间");
  const track = svg("svg", {
    viewBox: "0 0 1000 16",
    class: "track",
    preserveAspectRatio: "none",
    "aria-label": "样本分布、加载范围、缺口、告警及故障窗口",
  });
  const info = el("div", "replay-info"),
    start = el("span"),
    cursor = el("b"),
    end = el("span"),
    summary = el("span", "meta");
  info.append(start, cursor, end);
  const jumpStart = button("起点", () => seek(Number(slider.min))),
    jumpEnd = button("终点", () => seek(Number(slider.max)));
  const previous = button("上个样本", () => step(-1)),
    next = button("下个样本", () => step(1));
  const multiplier = select(
    "回放倍率",
    [0.5, 1, 2, 5, 10].map((n) => [n, n + "×"]),
    (v) => speed(+v),
  );
  multiplier.value = "1";
  const marks = select("跳转告警或故障", [["", "跳至告警 / 故障"]], (v) => {
    if (v !== "") seek(+v);
    marks.value = "";
  });
  function zoom(factor) {
    const tl = S.timeline;
    if (!tl?.samples) return;
    const first = tl.axis_first ?? tl.first,
      last = tl.axis_last ?? tl.last;
    const lo = S.from ?? first,
      hi = S.to ?? last;
    const width = Math.min(
      last - first,
      Math.max(1, Math.round((hi - lo) * factor)),
    );
    const begin = Math.max(
      first,
      Math.min(last - width, Math.round((S.at ?? hi) - width / 2)),
    );
    custom(
      null,
      null,
      new Date(begin).toISOString(),
      new Date(begin + width).toISOString(),
    );
  }
  const extra = el("details", "timeline-extra"),
    controls = el("div", "actions");
  extra.append(el("summary", "", "时间范围与图例"), controls);
  controls.append(
    button("放大时间范围", () => zoom(0.5)),
    button("缩小时间范围", () => zoom(2)),
    button("还原整段会话", () => {
      const select = $("range");
      select.value = "full";
      select.dispatchEvent(new Event("change"));
    }),
  );
  bar.append(
    jumpStart,
    previous,
    play,
    next,
    jumpEnd,
    multiplier,
    marks,
    summary,
  );
  const form = el("div", "actions");
  const date = (k) => {
    const n = el("input");
    n.id = k;
    n.type = "datetime-local";
    n.step = ".001";
    return n;
  };
  const f = date("from"),
    t = date("to");
  form.append(
    field("接收起始时间", f),
    field("接收结束时间", t),
    button("应用范围", () =>
      custom(f.valueAsNumber, t.valueAsNumber, f.value, t.value),
    ),
  );
  const legend = el("div", "timeline-key");
  legend.append(
    el("span", "", "归档采样"),
    el("span", "loaded", "已载明细"),
    el("span", "ordinary", "普通事件"),
    el("span", "gap", "缺口 / 警告"),
    el("span", "fault", "错误"),
    el("span", "window", "故障窗口"),
  );
  const sessionBounds = el("span", "meta");
  legend.append(sessionBounds);
  extra.append(legend);
  root.append(form, bar, track, slider, info, extra);
  slider.oninput = () => {
    seek(+slider.value);
  };
  slider.onkeydown = (e) => {
    if (e.key === "Home" || e.key === "End") {
      e.preventDefault();
      seek(e.key === "Home" ? S.timeline?.first : S.timeline?.last);
    }
  };
  let oldKey = "",
    prevMarks = "";
  return () => {
    root.hidden = S.mode !== "history";
    if (root.hidden) return;
    form.hidden = $("range").value !== "custom";
    const tl = S.timeline || {},
      lo = S.from ?? tl.axis_first ?? tl.first,
      hi = S.to ?? tl.axis_last ?? tl.last,
      at = S.at;
    if (lo != null && hi != null) {
      slider.min = lo;
      slider.max = hi;
      slider.value = at ?? hi;
    }
    for (const n of [slider, play, previous, next, jumpStart, jumpEnd])
      n.disabled = !tl.samples;
    set(play, S.playing ? "暂停回放" : "播放");
    multiplier.value = String(S.speed);
    const session = S.sessions.find((s) => s.id === S.session);
    set(
      sessionBounds,
      "会话 " + ts(session?.started_ms) + " – " + ts(session?.ended_ms),
    );
    set(start, ts(lo));
    set(cursor, at == null ? "无样本" : ts(at));
    set(end, ts(hi));
    set(
      summary,
      fmt(tl.samples, 0) +
        " 个样本 · " +
        (S.fleet ? "已载索引 " : "明细已载 ") +
        S.historyRows.length +
        " · 缺口 " +
        (tl.gap_count ?? "—"),
    );
    const loaded = S.historyRows,
      entries = [];
    const add = (v, name) => {
      if (v != null) entries.push([v, name + " " + clock(v)]);
    };
    for (const b of tl.bins || []) {
      add(b.info_ms, "普通");
      add(b.warn_ms, "警告");
      add(b.error_ms, "错误");
    }
    for (const w of tl.windows || []) add(w.at, "故障");
    const keys = JSON.stringify(entries);
    if (prevMarks !== keys) {
      prevMarks = keys;
      marks.replaceChildren(
        new Option("跳至事件 / 故障", ""),
        ...entries
          .sort((a, b) => a[0] - b[0])
          .map(([v, n]) => new Option(n, v)),
      );
    }
    const key = [
      S.version,
      lo,
      hi,
      loaded[0]?.id,
      loaded.at(-1)?.id,
      keys,
      tl.samples,
    ].join();
    if (oldKey !== key) {
      oldKey = key;
      const shapes = [];
      const x = (v) =>
        Math.max(0, Math.min(1000, (1000 * (v - lo)) / Math.max(1, hi - lo)));
      const rect = (a, b, y, h, fill, txt) => {
        const n = svg("rect", {
          x: a,
          y,
          width: Math.max(1, b - a),
          height: h,
          fill: "var(--" + fill + ")",
        });
        const title = svg("title");
        title.textContent = txt;
        n.append(title);
        shapes.push(n);
      };
      rect(0, 1000, 0, 16, "sub", "尚未加载原始样本");
      (tl.bins || []).forEach((b, i) => {
        if (b.samples)
          rect(
            x(tl.first + ((tl.last - tl.first) * i) / tl.bins.length),
            x(tl.first + ((tl.last - tl.first) * (i + 1)) / tl.bins.length),
            0,
            5,
            "gray",
            b.samples + " 个记录样本",
          );
      });
      if (loaded.length)
        rect(
          x(loaded[0].received_ms),
          x(loaded.at(-1).received_ms),
          6,
          5,
          "blue",
          "已加载明细",
        );
      for (const gap of tl.gaps || [])
        rect(x(gap[0]), x(gap[1]), 1, 5, "amber", "采样或接收间隔缺口");
      for (const w of tl.windows || [])
        rect(
          x(w.start_ms ?? w.at),
          x(w.end_ms ?? w.at),
          12,
          3,
          "purple",
          "故障窗口",
        );
      for (const [v, name] of entries)
        rect(
          x(v),
          x(v) + 2,
          0,
          12,
          name.startsWith("普通")
            ? "teal"
            : name.startsWith("警告")
              ? "amber"
              : "red",
          name,
        );
      track.replaceChildren(...shapes);
    }
    track.onclick = (e) => {
      const rect = track.getBoundingClientRect();
      if (tl.samples)
        seek(
          Math.round(lo + ((e.clientX - rect.left) / rect.width) * (hi - lo)),
        );
    };
    track.setAttribute("role", "img");
  };
}
