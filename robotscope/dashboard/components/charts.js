import { attr, el, set, svg } from "./ui.js";
import { clock, continuous, fmt, valid } from "../core/metrics.js";

const palette = ["blue", "teal", "amber", "purple", "pink", "gray"];
const color = (i) => "var(--" + palette[i % palette.length] + ")";
const stamp = (n) => n.toFixed(1);
const crosshairs = new Set();
function broadcast(at) {
  for (const cb of crosshairs) cb(at);
}
export function plot(
  parent,
  { unit = "%", max = null, area = false, height = 155 } = {},
) {
  const box = el("div", "plot"),
    legend = el("div", "legend"),
    tip = el("output", "tooltip"),
    s = svg("svg", {
      role: "img",
      "aria-label": parent.querySelector("h2")?.textContent + " · " + unit,
      tabindex: 0,
    }),
    grid = svg("g", { class: "grid-lines" }),
    curves = svg("g"),
    marks = svg("g"),
    highlights = svg("g"),
    active = svg("line", { class: "time-line" }),
    cross = svg("line", { class: "crosshair" }),
    empty = svg("text", { class: "empty-plot", "text-anchor": "middle" });
  s.append(grid, curves, marks, highlights, active, cross, empty);
  box.append(s, tip);
  parent.append(legend, box);
  let width = 550,
    series = [],
    opts = {},
    x0 = 0,
    x1 = 1,
    left = 40,
    end = 500,
    bottom = 125,
    stampList = [],
    signature = "";
  const tickTime = (t) =>
    opts.axis === "event" ? fmt(t / 1000, 4) + " s" : clock(t);
  let pointer = null;
  const x = (t) => left + ((t - x0) / Math.max(1, x1 - x0)) * (end - left);
  function position(line, t) {
    line.style.display = valid(t) && t >= x0 && t <= x1 ? "" : "none";
    if (line.style.display === "")
      attr(line, { x1: x(t), x2: x(t), y1: 8, y2: bottom });
  }
  function hover(t) {
    pointer = t;
    position(cross, t);
    if (t == null || t < x0 || t > x1 || !series.length) {
      tip.hidden = true;
      return;
    }
    const labels = [tickTime(t)];
    for (const row of series) {
      let best = null;
      for (const point of row.points)
        if (point && (!best || Math.abs(point[0] - t) < Math.abs(best[0] - t)))
          best = point;
      if (best && Math.abs(best[0] - t) <= Math.max(500, (x1 - x0) * 0.04))
        labels.push(
          row.label +
            " " +
            fmt(best[1], opts.digits ?? 1) +
            " " +
            unit +
            " @" +
            tickTime(best[0]),
        );
    }
    set(tip, labels.join(" · "));
    tip.hidden = false;
    tip.style.left = Math.max(3, Math.min(62, (x(t) / width) * 100)) + "%";
  }
  crosshairs.add(hover);
  tip.hidden = true;
  s.onpointermove = (e) => {
    const r = s.getBoundingClientRect();
    broadcast(
      x0 +
        ((((e.clientX - r.left) * width) / r.width - left) / (end - left)) *
          (x1 - x0),
    );
  };
  s.onpointerleave = () => broadcast(null);
  s.onblur = () => broadcast(null);
  s.onkeydown = (e) => {
    if (!["ArrowRight", "ArrowLeft", "Enter"].includes(e.key)) return;
    e.preventDefault();
    if (e.key === "Enter") {
      if (valid(pointer)) opts.seek?.(Math.round(pointer));
      return;
    }
    const i = stampList.findIndex((v) => v >= (pointer ?? x0));
    broadcast(
      stampList[
        Math.max(
          0,
          Math.min(stampList.length - 1, i + (e.key === "ArrowRight" ? 1 : -1)),
        )
      ],
    );
  };
  s.onwheel = (e) => {
    if (!opts.zoom || !e.ctrlKey) return;
    e.preventDefault();
    opts.zoom(pointer ?? (x0 + x1) / 2, e.deltaY < 0 ? 0.5 : 2);
  };
  s.onclick = () => {
    if (valid(pointer)) opts.seek?.(Math.round(pointer));
  };
  function draw() {
    end = width - 8;
    bottom = height - 25;
    attr(s, { viewBox: "0 0 " + width + " " + height });
    s.style.height = height + "px";
    const all = series.flatMap((row) =>
      row.points.filter((p) => p && valid(p[1])),
    );
    stampList = [...new Set(all.map((p) => p[0]))].sort((a, b) => a - b);
    x0 = opts.from ?? stampList[0] ?? 0;
    x1 = opts.to ?? stampList.at(-1) ?? x0 + 1;
    if (x1 <= x0) x1 = x0 + 1;
    const hi = max ?? (all.reduce((m, p) => Math.max(m, p[1]), 0) * 1.08 || 1);
    const lo = Math.min(
      0,
      all.reduce((m, p) => Math.min(m, p[1]), 0),
    );
    const y = (v) =>
      bottom - ((v - lo) / Math.max(0.0001, hi - lo)) * (bottom - 10);
    const gridKey = [opts.axis, width, hi, lo, x0, x1].join();
    if (signature !== gridKey) {
      signature = gridKey;
      if (!grid.children.length) {
        for (let i = 0; i < 4; i++)
          grid.append(svg("line"), svg("text", { "text-anchor": "end" }));
        for (const anchor of ["start", "middle", "end"])
          grid.append(svg("text", { "text-anchor": anchor }));
      }
      for (let i = 0; i <= 3; i++) {
        const val = lo + ((hi - lo) * i) / 3,
          py = y(val);
        attr(grid.children[2 * i], { x1: left, x2: end, y1: py, y2: py });
        const tick = grid.children[2 * i + 1];
        attr(tick, { x: left - 5, y: py + 3 });
        set(tick, fmt(val, hi < 5 ? 1 : 0));
      }
      for (let i = 0; i < 3; i++) {
        const tick = grid.children[8 + i];
        attr(tick, { x: left + ((end - left) * i) / 2, y: height - 5 });
        set(tick, tickTime(x0 + ((x1 - x0) * i) / 2));
      }
    }
    while (curves.children.length > series.length) curves.lastChild.remove();
    while (legend.children.length > series.length) legend.lastChild.remove();
    series.forEach((row, i) => {
      let group = curves.children[i],
        item = legend.children[i];
      if (!group) {
        group = svg("g");
        group.append(
          svg("path", { class: "area" }),
          svg("path", {
            fill: "none",
            "stroke-width": 1.8,
            "vector-effect": "non-scaling-stroke",
            "stroke-linejoin": "round",
          }),
        );
        curves.append(group);
      }
      if (!item) {
        item = el("span");
        item.append(el("i"), el("span"));
        legend.append(item);
      }
      const ink = row.color || color(i);
      item.firstChild.style.backgroundColor = ink;
      set(item.children[1], row.label + " · " + unit);
      if (row.help && item.children[2] !== row.help) {
        item.children[2]?.remove();
        item.append(row.help);
      }
      let path = "",
        fill = "",
        first = null,
        last = null;
      const close = () => {
        if (last && first)
          fill +=
            "L" +
            stamp(x(last[0])) +
            "," +
            bottom +
            " L" +
            stamp(x(first[0])) +
            "," +
            bottom +
            "Z";
        first = last = null;
      };
      for (const p of row.points) {
        if (!p || !valid(p[1])) {
          close();
          continue;
        }
        const coord = stamp(x(p[0])) + "," + stamp(y(p[1])),
          op = last ? "L" : "M";
        path += op + coord;
        fill += op + coord;
        if (!last) {
          first = p;
          path += "l0.3,0";
        }
        last = p;
      }
      close();
      attr(group.lastChild, {
        d: path,
        stroke: ink,
        "stroke-dasharray": row.dashed ? "6 4" : "none",
      });
      attr(group.firstChild, { d: area && i === 0 ? fill : "", fill: ink });
    });
    const visible = (opts.marks || [])
      .filter((m) => m.at >= x0 && m.at <= x1)
      .slice(-80);
    while (marks.children.length > visible.length) marks.lastChild.remove();
    visible.forEach((m, i) => {
      let n = marks.children[i];
      if (!n) {
        n = svg("line");
        n.append(svg("title"));
        marks.append(n);
      }
      attr(n, {
        x1: x(m.at),
        x2: x(m.at),
        y1: 8,
        y2: bottom,
        class: "marker " + (m.tone || "warn"),
      });
      set(n.firstChild, m.label || clock(m.at));
    });
    highlights.replaceChildren();
    for (const p of (opts.highlights || []).slice(0, 80)) {
      if (p.t < x0 || p.t > x1) continue;
      const n = svg("circle", {
        cx: x(p.t),
        cy: y(p.v),
        r: 5,
        class: "tail-dot",
        fill: p.color || "var(--amber)",
        "data-trace": p.trace,
        "aria-label": p.label,
        role: "button",
        tabindex: 0,
      });
      const desc = svg("title");
      desc.textContent = p.label;
      n.append(desc);
      n.onclick = (e) => {
        e.stopPropagation();
        opts.pick?.(p);
      };
      n.onkeydown = (e) => {
        if (e.key === "Enter" || e.key === " ") {
          e.preventDefault();
          n.onclick(e);
        }
      };
      highlights.append(n);
    }
    attr(empty, { x: width / 2, y: height / 2 });
    set(empty, all.length ? "" : "暂无有效样本");
    position(active, opts.cursor);
    hover(pointer);
  }
  const observer = new ResizeObserver((entries) => {
    const w = Math.floor(entries[0].contentRect.width);
    if (w > 100 && width !== w) {
      width = w;
      draw();
    }
  });
  observer.observe(box);
  const update = (data, o = {}) => {
    series = data;
    opts = o;
    draw();
  };
  update.cursor = (t) => {
    opts.cursor = t;
    position(active, t);
  };
  update.dispose = () => {
    observer.disconnect();
    crosshairs.delete(hover);
  };
  return update;
}
export function line(rows, label, read) {
  const points = [];
  let prev;
  for (const r of rows) {
    if (prev && !continuous(prev, r)) points.push(null);
    const v = read(r);
    points.push(valid(v) ? [r.received_ms, v] : null);
    prev = r;
  }
  return { label, points };
}
export function options(ctx, seek) {
  return {
    from: ctx.rows[0]?.received_ms,
    to: ctx.rows.length
      ? Math.max(ctx.rows.at(-1).received_ms, ctx.time)
      : undefined,
    cursor: ctx.time,
    marks: ctx.events
      .filter((e) => ["WARN", "ERROR", "FATAL"].includes(e.level))
      .map((e) => ({
        at: e.at_ms,
        label: e.type,
        tone: e.level === "WARN" ? "warn" : "error",
      })),
    seek,
  };
}
export function plane(parent, radar = false) {
  const c = el("canvas", "plane");
  c.setAttribute("aria-label", radar ? "雷达平面采样" : "平面里程计轨迹");
  parent.append(c);
  let points = [],
    range = 1;
  function draw() {
    const w = Math.max(200, c.clientWidth),
      h = 170,
      dpr = window.devicePixelRatio || 1;
    c.width = w * dpr;
    c.height = h * dpr;
    const g = c.getContext("2d");
    if (!g) return;
    g.scale(dpr, dpr);
    const style = getComputedStyle(c);
    g.strokeStyle = style.getPropertyValue("--border");
    g.lineWidth = 1;
    const xs = points.map((p) => p[0]),
      ys = points.map((p) => p[1]),
      left = Math.min(...xs),
      right = Math.max(...xs),
      low = Math.min(...ys),
      high = Math.max(...ys);
    const cx = radar ? 0 : (left + right) / 2,
      cy = radar ? 0 : (low + high) / 2;
    const scale = radar
      ? (h - 18) / (2 * range)
      : Math.min(
          (w - 22) / Math.max(0.1, right - left),
          (h - 22) / Math.max(0.1, high - low),
        );
    g.beginPath();
    g.moveTo(0, h / 2);
    g.lineTo(w, h / 2);
    g.moveTo(w / 2, 0);
    g.lineTo(w / 2, h);
    g.stroke();
    if (radar)
      for (const f of [0.5, 1]) {
        g.beginPath();
        g.arc(w / 2, h / 2, f * range * scale, 0, Math.PI * 2);
        g.stroke();
      }
    g.fillStyle = g.strokeStyle = style.getPropertyValue("--teal");
    g.beginPath();
    points.forEach(([x, y], i) => {
      const px = w / 2 + (x - cx) * scale,
        py = h / 2 - (y - cy) * scale;
      if (radar || !i) g.fillRect(px - 1.5, py - 1.5, 3, 3);
      if (!radar) {
        if (i) g.lineTo(px, py);
        else g.moveTo(px, py);
      }
    });
    g.stroke();
  }
  const ro = new ResizeObserver(draw);
  ro.observe(c);
  const update = (p, r = 1) => {
    points = p.filter((v) => Array.isArray(v) && v.every(valid)).slice(-1000);
    range = r > 0 ? r : 1;
    draw();
  };
  update.dispose = () => ro.disconnect();
  return update;
}
