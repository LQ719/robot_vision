import { el, button, set } from "./ui.js";
import { fmt, valid } from "../core/metrics.js";

export const phases = {
  DFS: ["探索", "#da653b"],
  BACKTRACK: ["回溯", "#7057b5"],
  FRONTIER: ["前沿补查", "#007e9a"],
  HOME: ["返航", "#198166"],
  VISUAL: ["视觉补查", "#b48613"],
  UNKNOWN: ["未分阶段", "#4279ac"],
};
const groups = {
  map: "占据栅格",
  track: "实际轨迹",
  path: "当前规划",
  topology: "DFS 拓扑",
  scan: "激光点",
  objects: "语义物体",
  goals: "目标与前沿",
  pose: "位姿",
};
const xy = (p) => p && Number.isFinite(p[0]) && Number.isFinite(p[1]);
// Observer sends rows from the lower-left grid origin. Canvas rows start at the top.
export function gridCanvas(m) {
  const { width: w, height: h, origin, resolution, rle } = m;
  if (![w, h].every((n) => Number.isInteger(n) && n > 0 && n <= 512) ||
      !Array.isArray(origin) || origin.length !== 3 || !origin.every(valid) ||
      !valid(resolution) || resolution <= 0 || typeof rle !== "string" || rle.length > 16384)
    return null;
  let runs;
  try {
    runs = atob(rle);
  } catch {
    return null;
  }
  const tile = el("canvas"),
    palette = [[46, 61, 75], [191, 205, 209], [15, 25, 35]];
  tile.width = w;
  tile.height = h;
  const ctx = tile.getContext("2d"),
    pixels = ctx.createImageData(w, h);
  let pos = 0;
  for (let i = 0; i < runs.length; i++) {
    const value = runs.charCodeAt(i),
      color = palette[value >> 6],
      end = pos + (value & 63) + 1;
    if (!color || end > w * h) return null;
    for (; pos < end; pos++) {
      const offset = 4 * ((h - 1 - Math.floor(pos / w)) * w + (pos % w));
      pixels.data.set(color, offset);
      pixels.data[offset + 3] = 255;
    }
  }
  if (pos !== w * h) return null;
  ctx.putImageData(pixels, 0, 0);
  return tile;
}

export function spatial(parent, selectItem = () => {}) {
  const box = el("div", "mapbox"),
    header = el("div", "maptools"),
    canvas = el("canvas", "spatial"),
    info = el("div", "mapinfo"),
    key = el("div", "maplayers");
  canvas.tabIndex = 0;
  canvas.setAttribute(
    "aria-label",
    "米制坐标地图，可拖动平移、滚轮缩放或点击查看实测要素",
  );
  const layers = new Set(Object.keys(groups)),
    visible = new Set(Object.keys(phases)),
    toggles = new Map();
  let data = {},
    image = null,
    scale = 36,
    cx = 0,
    cy = 0,
    w = 1,
    h = 1,
    alpha = 0.88,
    follow = false,
    drag = null,
    dirty = 0,
    dead = false,
    id = "",
    hits = [],
    selected = "",
    fitPending = true;
  const X = (x) => w / 2 + (x - cx) * scale,
    Y = (y) => h / 2 - (y - cy) * scale;
  function checkbox(name, label, enabled, fn) {
    const l = el("label", "check"),
      cb = el("input");
    cb.type = "checkbox";
    cb.checked = enabled;
    cb.onchange = () => {
      fn(cb.checked);
      schedule();
    };
    l.append(cb, document.createTextNode(label));
    l.title = label;
    key.append(l);
    toggles.set(name, l);
    return cb;
  }
  for (const [k, v] of Object.entries(groups))
    checkbox(k, v, true, (on) => (on ? layers.add(k) : layers.delete(k)));
  for (const [k, [v, color]] of Object.entries(phases)) {
    checkbox(k, v, true, (on) => (on ? visible.add(k) : visible.delete(k)));
    toggles.get(k).style.color = color;
  }
  function zoom(f, x = w / 2, y = h / 2) {
    const a = (x - w / 2) / scale,
      b = (h / 2 - y) / scale;
    scale = Math.max(0.2, Math.min(4000, scale * f));
    cx += a - (x - w / 2) / scale;
    cy += b - (h / 2 - y) / scale;
    schedule();
  }
  const opacity = el("input");
  opacity.type = "range";
  opacity.min = 0;
  opacity.max = 100;
  opacity.value = 88;
  opacity.setAttribute("aria-label", "栅格透明度");
  opacity.oninput = () => {
    alpha = opacity.value / 100;
    schedule();
  };
  const followBtn = button("跟随位姿", () => {
    follow = !follow;
    followBtn.setAttribute("aria-pressed", String(follow));
    schedule();
  });
  header.append(
    button("−", () => zoom(0.8)),
    button("+", () => zoom(1.25)),
    button("适应视野", fit),
    followBtn,
    button("全屏", () => {
      (document.fullscreenElement
        ? document.exitFullscreen()
        : box.requestFullscreen()
      ).catch(() => set(info, "当前窗口不支持全屏"));
    }),
    opacity,
  );
  box.append(header, canvas, info, key);
  parent.append(box);
  function fit() {
    if (w < 3 || h < 3) {
      fitPending = true;
      return;
    }
    const points = [
      ...(data.trajectory || []),
      ...(data.objects || []).map((o) => o.map_xy_m),
      ...(data.topology?.nodes || []).map((n) => n.pose),
      ...(data.path || []),
    ].filter(xy);
    if (data.pose) points.push([data.pose.x, data.pose.y]);
    if (image && data.map && (!points.length || data.map.rle)) {
      const [x, y, a] = data.map.origin,
        r = data.map.resolution;
      for (const u of [0, image.width * r])
        for (const v of [0, image.height * r])
          points.push([
            x + u * Math.cos(a) - v * Math.sin(a),
            y + u * Math.sin(a) + v * Math.cos(a),
          ]);
    }
    if (!points.length) points.push([-2, -2], [2, 2]);
    let minX = Infinity,
      maxX = -Infinity,
      minY = Infinity,
      maxY = -Infinity;
    for (const p of points)
      if (xy(p)) {
        minX = Math.min(minX, p[0]);
        maxX = Math.max(maxX, p[0]);
        minY = Math.min(minY, p[1]);
        maxY = Math.max(maxY, p[1]);
      }
    cx = (minX + maxX) / 2;
    cy = (minY + maxY) / 2;
    scale = Math.min(
      (w - 54) / Math.max(2, maxX - minX),
      (h - 54) / Math.max(2, maxY - minY),
    );
    fitPending = false;
    schedule();
  }
  function schedule() {
    if (!dead && !dirty) dirty = requestAnimationFrame(draw);
  }
  function draw() {
    dirty = 0;
    const width = canvas.clientWidth,
      height = canvas.clientHeight;
    if (!width || !height) return;
    w = width;
    h = height;
    const dpr = Math.min(2, window.devicePixelRatio || 1);
    if (
      canvas.width !== Math.round(w * dpr) ||
      canvas.height !== Math.round(h * dpr)
    ) {
      canvas.width = Math.round(w * dpr);
      canvas.height = Math.round(h * dpr);
    }
    if (fitPending) fit();
    if (follow && data.pose) {
      cx = data.pose.x;
      cy = data.pose.y;
    }
    const g = canvas.getContext("2d");
    g.setTransform(dpr, 0, 0, dpr, 0, 0);
    g.fillStyle = "#172631";
    g.fillRect(0, 0, w, h);
    hits = [];
    if (layers.has("map") && image && data.map) {
      const m = data.map;
      g.save();
      g.translate(X(m.origin[0]), Y(m.origin[1]));
      g.rotate(-m.origin[2]);
      g.globalAlpha = alpha;
      g.imageSmoothingEnabled = false;
      const iw = image.width * m.resolution * scale,
        ih = image.height * m.resolution * scale;
      g.drawImage(image, 0, -ih, iw, ih);
      g.restore();
    }
    const step = Math.pow(10, Math.floor(Math.log10(85 / scale))),
      gap = step * scale;
    if (gap >= 6) {
      g.strokeStyle = "rgba(126,158,175,.17)";
      g.lineWidth = 0.6;
      g.beginPath();
      for (let x = ((X(0) % gap) + gap) % gap; x < w; x += gap) {
        g.moveTo(x, 0);
        g.lineTo(x, h);
      }
      for (let y = ((Y(0) % gap) + gap) % gap; y < h; y += gap) {
        g.moveTo(0, y);
        g.lineTo(w, y);
      }
      g.stroke();
    }
    function path(points, color, width) {
      g.beginPath();
      g.strokeStyle = color;
      g.lineWidth = width;
      let start = true;
      for (const p of points) {
        if (!xy(p)) {
          start = true;
          continue;
        }
        if (start) g.moveTo(X(p[0]), Y(p[1]));
        else g.lineTo(X(p[0]), Y(p[1]));
        start = false;
      }
      g.stroke();
    }
    function mark(p, color, r, text, item) {
      if (!xy(p)) return;
      const x = X(p[0]),
        y = Y(p[1]);
      g.fillStyle = color;
      g.beginPath();
      g.arc(x, y, r, 0, 2 * Math.PI);
      g.fill();
      if (text) {
        g.font = "11px sans-serif";
        g.lineWidth = 3;
        g.strokeStyle = "#15242b";
        g.strokeText(text, x + r + 3, y - 2);
        g.fillStyle = "#fff";
        g.fillText(text, x + r + 3, y - 2);
      }
      if (item) hits.push([x, y, item]);
    }
    if (layers.has("topology")) {
      for (const e of data.topology?.edges || [])
        path(
          e.trajectory || [],
          selected === "edge/" + e.id ? "#ffce58" : "#6773b5",
          selected === "edge/" + e.id ? 4 : 1.6,
        );
      for (const n of data.topology?.nodes || [])
        mark(n.pose, "#7665d7", 3, "", ["node", n]);
    }
    if (layers.has("track")) {
      let start = 0;
      const t = data.trajectory || [];
      for (let i = 1; i <= t.length; i++) {
        if (i === t.length || t[i][2] !== t[start][2]) {
          const phase = phases[t[start][2]] ? t[start][2] : "UNKNOWN";
          if (visible.has(phase))
            path(t.slice(Math.max(0, start - 1), i), phases[phase][1], 2.3);
          start = i;
        }
      }
    }
    if (layers.has("path")) path(data.path || [], "#ec4aa5", 3);
    if (layers.has("scan"))
      for (const p of data.scan || []) mark(p, "#13b6b7", 1.4);
    if (layers.has("goals")) {
      for (const f of data.frontiers || [])
        mark([f.boundary_x, f.boundary_y], "#e68041", 3);
      for (const [k, t] of [
        ["home", "起点"],
        ["target", "目标"],
      ])
        if (data[k]) mark([data[k].x, data[k].y], "#e69630", 4, t);
    }
    if (layers.has("objects"))
      for (const o of data.objects || [])
        mark(o.map_xy_m, "#bb365d", o.id === selected ? 8 : 5, o.id, [
          "object",
          o,
        ]);
    if (layers.has("pose") && data.pose) {
      const p = data.pose;
      mark([p.x, p.y], "#035e86", 6, "机器人");
      if (valid(p.yaw)) {
        g.save();
        g.translate(X(p.x), Y(p.y));
        g.rotate(-p.yaw);
        g.fillStyle = "#00a8d0";
        g.beginPath();
        g.moveTo(15, 0);
        g.lineTo(0, -5);
        g.lineTo(0, 5);
        g.fill();
        g.restore();
      }
    }
    g.fillStyle = "#11212ddd";
    g.fillRect(6, h - 27, 116, 21);
    g.fillStyle = "#edf4f7";
    g.font = "12px monospace";
    g.fillText(fmt(step, 3) + " m / 格", 13, h - 12);
  }
  function update(d) {
    const old = data.map;
    data = d;
    const changed = id !== d.id;
    if (changed) {
      id = d.id;
      image = null;
      fitPending = true;
      selected = "";
      if (d.mapUrl) {
        const im = new Image();
        im.onload = () => {
          if (!dead && id === d.id) {
            image = im;
            if (
              !d.pose &&
              !d.trajectory?.length &&
              !d.topology?.nodes?.length &&
              !d.objects?.length &&
              !d.path?.length
            )
              fitPending = true;
            schedule();
          }
        };
        im.onerror = () => {
          if (!dead && id === d.id) set(info, "栅格无法读取");
        };
        im.src = d.mapUrl;
      }
    }
    if (d.map?.rle) {
      const resized = old?.width !== d.map.width || old?.height !== d.map.height;
      if (changed || resized || d.map.rle !== old?.rle)
        image = gridCanvas(d.map);
      if (resized) fitPending = true;
    } else if (old?.rle && !d.mapUrl) {
      image = null;
    }
    const available = {
      map: d.mapUrl || (d.map?.rle && image),
      track: d.trajectory?.length,
      path: d.path?.length,
      topology: d.topology?.nodes?.length,
      scan: d.scan?.length,
      objects: d.objects?.length,
      goals: d.home || d.target || d.frontiers?.length,
      pose: d.pose,
    };
    for (const k of Object.keys(groups)) toggles.get(k).hidden = !available[k];
    const active = new Set((d.trajectory || []).map((p) => p[2]));
    for (const k of Object.keys(phases)) toggles.get(k).hidden = !active.has(k);
    followBtn.disabled = !d.pose;
    opacity.hidden = opacity.disabled = !available.map;
    set(
      info,
      (d.frame || "坐标系未记录") +
        " · " +
        (d.label || "") +
        " · " +
        (d.map?.resolution
          ? fmt(d.map.resolution, 3) + " m/格栅"
          : "无占据栅格"),
    );
    schedule();
  }
  canvas.onwheel = (e) => {
    e.preventDefault();
    zoom(e.deltaY < 0 ? 1.18 : 1 / 1.18, e.offsetX, e.offsetY);
  };
  canvas.onpointerdown = (e) => {
    drag = [e.clientX, e.clientY, cx, cy];
    canvas.setPointerCapture(e.pointerId);
  };
  canvas.onpointermove = (e) => {
    if (drag) {
      follow = false;
      followBtn.setAttribute("aria-pressed", "false");
      cx = drag[2] - (e.clientX - drag[0]) / scale;
      cy = drag[3] + (e.clientY - drag[1]) / scale;
      schedule();
    } else
      set(
        info,
        (data.frame || "坐标系未记录") +
          " · x " +
          fmt(cx + (e.offsetX - w / 2) / scale, 2) +
          " m · y " +
          fmt(cy - (e.offsetY - h / 2) / scale, 2) +
          " m",
      );
  };
  canvas.onpointerup = (e) => {
    if (drag && Math.hypot(e.clientX - drag[0], e.clientY - drag[1]) < 5) {
      const near = hits
        .map(([x, y, item]) => [Math.hypot(x - e.offsetX, y - e.offsetY), item])
        .sort((a, b) => a[0] - b[0])[0];
      if (near && near[0] < 14) selectItem(...near[1]);
      else {
        const pts = (data.trajectory || []).filter((p) => valid(p[3]));
        let best = null,
          dist = 12;
        for (const p of pts) {
          const d = Math.hypot(X(p[0]) - e.offsetX, Y(p[1]) - e.offsetY);
          if (d < dist) {
            best = p;
            dist = d;
          }
        }
        if (best) selectItem("time", best[3]);
      }
    }
    drag = null;
  };
  canvas.onpointercancel = () => {
    drag = null;
  };
  canvas.onkeydown = (e) => {
    if (e.key === "+" || e.key === "=") zoom(1.2);
    if (e.key === "-") zoom(1 / 1.2);
    if (e.key === "Home") fit();
  };
  const ro = new ResizeObserver(schedule);
  ro.observe(canvas);
  async function exportPng() {
    if (!data.id || dead || (data.mapUrl && !image))
      throw Error("请等待当前地图栅格加载完成");
    draw();
    const report = document.createElement("canvas");
    report.width = Math.max(800, canvas.width);
    report.height = canvas.height + 92;
    const g = report.getContext("2d");
    g.fillStyle = "#172631";
    g.fillRect(0, 0, report.width, report.height);
    g.drawImage(canvas, 0, 0);
    g.fillStyle = "#ecf3f4";
    g.font = "16px sans-serif";
    g.fillText(
      "RobotScope · " + (data.label || "观测快照"),
      14,
      canvas.height + 23,
    );
    g.font = "14px sans-serif";
    g.fillText(
      data.id + " · " + (data.frame || "无坐标系"),
      14,
      canvas.height + 47,
    );
    g.fillText(
      [...layers]
        .filter((k) => !toggles.get(k)?.hidden)
        .map((k) => groups[k])
        .join(" · "),
      14,
      canvas.height + 71,
    );
    const blob = await new Promise((resolve) =>
      report.toBlob(resolve, "image/png"),
    );
    if (!blob) throw Error("图像编码失败");
    const url = URL.createObjectURL(blob),
      link = document.createElement("a");
    link.href = url;
    link.download = data.id.replaceAll("/", "-") + "-map.png";
    link.click();
    setTimeout(() => URL.revokeObjectURL(url), 1000);
  }
  return {
    update,
    exportPng,
    select: (k) => {
      selected = k;
      schedule();
    },
    dispose() {
      dead = true;
      ro.disconnect();
      cancelAnimationFrame(dirty);
      image = null;
    },
  };
}
