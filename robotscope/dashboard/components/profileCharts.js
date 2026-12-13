import { svg, el } from "./ui.js";
import { fmt } from "../core/metrics.js";
export function shape(parent, tag, attrs, text) {
  const n = svg(tag, attrs);
  if (text != null) n.textContent = text;
  parent.append(n);
  return n;
}
export function distribution(box, s, unit) {
  const g = shape(box, "svg", {
    class: "profile-plot histogram",
    viewBox: "0 0 550 218",
    role: "img",
    "aria-label": "时延直方图及累积分布图",
  });
  const bins = s.min === s.max ? [s.n] : s.bins,
    w = 446 / bins.length,
    max = Math.max(...bins),
    x = (i) => 46 + i * w;
  for (let i = 0; i <= 4; i++) {
    const y = 176 - 36 * i;
    shape(g, "line", { x1: 46, x2: 492, y1: y, y2: y, stroke: "var(--grid)" });
    shape(
      g,
      "text",
      { x: 39, y: y + 4, "text-anchor": "end" },
      fmt((max * i) / 4, 1),
    );
    shape(g, "text", { x: 500, y: y + 4 }, 25 * i + "%");
  }
  let cumulative = 0,
    d = "M46,176";
  bins.forEach((n, i) => {
    cumulative += n;
    const y = 176 - (n / max) * 144,
      pct = cumulative / s.n;
    const bar = shape(g, "rect", {
      x: x(i) + 1,
      y,
      width: w - 2,
      height: 176 - y,
      rx: 2,
      fill: "var(--blue)",
      opacity: 0.78,
      "data-count": n,
    });
    const value = (j) => fmt(s.min + ((s.max - s.min) * j) / bins.length, 3);
    shape(
      bar,
      "title",
      {},
      value(i) +
        " 至 " +
        value(i + 1) +
        " " +
        unit +
        " · " +
        n +
        " 个 · 累计 " +
        fmt(pct * 100) +
        "%",
    );
    d += " H" + x(i + 1) + " V" + (176 - pct * 144);
    if (i % 4 === 0)
      shape(g, "text", { x: x(i), y: 196, "text-anchor": "middle" }, value(i));
  });
  shape(
    g,
    "text",
    { x: 492, y: 196, "text-anchor": "end" },
    fmt(s.max, 3) + " " + unit,
  );
  shape(g, "path", {
    d,
    stroke: "var(--teal)",
    fill: "none",
    "stroke-width": 2.5,
    "data-total": cumulative,
  });
  shape(g, "text", { x: 46, y: 17, class: "count-label" }, "■ 样本数量");
  shape(
    g,
    "text",
    { x: 368, y: 17, class: "fraction-label" },
    "━ 累计占比（CDF）",
  );
  box.append(
    el(
      "div",
      "meta",
      Object.entries(s.percentiles)
        .sort(([a], [b]) => Number(a) - Number(b))
        .map(([k, v]) => "P" + k + "  " + fmt(v, 3))
        .join("　·　"),
    ),
  );
}
