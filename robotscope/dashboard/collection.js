"use strict";
let collectionData = {},
  collectionPick = {},
  collectionMode = "navigation",
  collectionTicket = 0;
async function loadCollection() {
  const ticket = ++collectionTicket;
  try {
    const result = await api("collection", collectionPick);
    if (ticket !== collectionTicket) return;
    collectionData = result;
    if (ui.tab === "collection") render();
  } catch (err) {
    $("notice").textContent = err.message;
  }
}
let replaySettings = { kind: "navigation", domain: 97, rate: 1, fault: "" };
async function recordButton(action, extra = {}) {
  try {
    const response = await fetch("/api/collection", {
      method: "POST",
      headers: {
        "Content-Type": "application/json",
        "X-RobotScope-Token": collectionData.token,
      },
      body: JSON.stringify({ action, mode: collectionMode, ...extra }),
    });
    const result = await response.json();
    if (!response.ok) throw Error(result.error);
    if (action === "start") collectionPick = {};
    $("notice").textContent =
      "请求已提交 " + (result.session || result.replay?.session || "");
    setTimeout(loadCollection, 550);
  } catch (err) {
    $("notice").textContent = err.message;
  }
}
function sensorPlot(parent, title, points, radar) {
  const box = panel(parent, title),
    canvas = el("canvas");
  canvas.width = 520;
  canvas.height = 220;
  canvas.style.maxWidth = "100%";
  box.append(canvas);
  const c = canvas.getContext("2d");
  if (!c || !points.length) {
    box.append(el("p", "尚无有效观测"));
    return;
  }
  const xs = points.map((p) => p[0]),
    ys = points.map((p) => p[1]);
  const cx = radar ? 0 : (Math.max(...xs) + Math.min(...xs)) / 2,
    cy = radar ? 0 : (Math.max(...ys) + Math.min(...ys)) / 2;
  const scale = radar
    ? 98
    : Math.min(
        484 / Math.max(0.1, Math.max(...xs) - Math.min(...xs)),
        196 / Math.max(0.1, Math.max(...ys) - Math.min(...ys)),
      );
  c.strokeStyle = "#8896a0";
  c.beginPath();
  c.moveTo(250, 110);
  c.lineTo(270, 110);
  c.moveTo(260, 100);
  c.lineTo(260, 120);
  c.stroke();
  c.strokeStyle = c.fillStyle = "#1e9d91";
  c.beginPath();
  points.forEach(([x, y], i) => {
    const u = 260 + (x - cx) * scale,
      v = 110 - (y - cy) * scale;
    if (radar) c.fillRect(u - 1, v - 1, 3, 3);
    else if (i) c.lineTo(u, v);
    else {
      c.moveTo(u, v);
      c.fillRect(u - 2, v - 2, 4, 4);
    }
  });
  c.stroke();
}
function renderCollection(root) {
  const d = collectionData,
    sel = d.selected,
    rec = sel?.recording || {},
    m = sel?.manifest || {},
    row = panel(root, "传感器录制");
  if (d.enabled) {
    const mode = el("select");
    ["monitor", "navigation", "full", "diagnostic"].forEach((k) =>
      mode.append(opt(k, k)),
    );
    mode.value = collectionMode;
    mode.onchange = () => {
      collectionMode = mode.value;
    };
    const start = button("开始录制", () => recordButton("start")),
      stop = button("停止录制", () => recordButton("stop"));
    start.disabled = d.owned_running;
    stop.disabled = !d.owned_running;
    row.append(mode, start, stop);
  }
  table(
    panel(root, "采集会话"),
    ["机器人", "Session", "环境", "模式", "数据来源", "状态"],
    (d.sessions || []).map((s) => [
      s.robot,
      button(s.session, () => {
        collectionPick = { robot: s.robot, session: s.session };
        loadCollection();
      }),
      s.environment,
      s.mode,
      s.labels === "isolated_fixture" ? "隔离测试" : "现场录制",
      s.state,
    ]),
  );
  if (!sel) return;
  table(
    row,
    ["Session", "状态", "录制秒数", "文件 MiB", "队列峰值 KiB", "时钟段"],
    [
      [
        m.session,
        m.state,
        num(rec.elapsed_s),
        mib(rec.bytes),
        num(rec.queue_peak_bytes / 1024),
        rec.clock_epoch,
      ],
    ],
  );
  const streams = Object.entries(rec.streams || {}).filter(
    ([k, s]) => s.received || rec.graph?.[k]?.state !== "undiscovered",
  );
  table(
    panel(root, "话题与接收质量"),
    [
      "话题",
      "发现状态",
      "累计接收",
      "平均 Hz",
      "写入",
      "队列丢失率",
      "空间预算丢弃",
      "DDS 报告丢失",
    ],
    streams.map(([k, s]) => [
      k,
      rec.graph?.[k]?.state,
      s.received,
      s.last_rx_ns > s.first_rx_ns
        ? num(((s.received - 1) * 1e9) / (s.last_rx_ns - s.first_rx_ns))
        : "—",
      s.written,
      s.received ? num((100 * s.dropped) / s.received) + "%" : "—",
      s.budget_dropped ?? 0,
      s.dds_reported_lost,
    ]),
  );
  table(
    panel(root, "Episode 与任务结果"),
    ["任务", "结果", "原因", "有效 / 总步数"],
    (sel.episodes || []).map((e) => [
      e.episode,
      e.outcome,
      e.reason,
      pair(e.valid, e.rows),
    ]),
  );
  const b = sel.board_spool || {};
  table(
    panel(root, "关键记录补传"),
    ["最后上报的链路", "待传条数", "已确认条数", "重试次数", "电脑已收条数"],
    [
      [
        b.connection,
        b.pending,
        b.acked,
        b.retries,
        Object.values(sel.backfill || {}).reduce((a, n) => a + n, 0),
      ],
    ],
  );
  table(
    panel(root, "故障时间线"),
    ["接收时间", "原因", "故障前 / 后（秒）"],
    (sel.faults || []).map((f) => [
      ts(f.at_rx_ns / 1e6),
      f.reason,
      pair(num(f.observed_pre_s), num(f.observed_post_s)),
    ]),
  );
  if (sel.preview?.laser?.length) {
    const p = sel.preview,
      pts = [];
    p.laser.forEach((r, i) => {
      if (p.mask[i]) {
        const a = Math.PI * ((i * 2) / p.laser.length - 1);
        pts.push([r * Math.cos(a), r * Math.sin(a)]);
      }
    });
    sensorPlot(root, "轨迹 · 平面坐标（米）", p.trajectory, false);
    sensorPlot(root, "决策雷达 · 半径 " + p.ranges_m + " 米", pts, true);
  }
  const report = panel(root, "训练数据与回放");
  if (sel.dataset)
    report.append(
      el(
        "p",
        "有效样本 " +
          sel.dataset.valid +
          " / " +
          sel.dataset.rows +
          " · " +
          sel.dataset.method,
      ),
      el("code", sel.dataset.path),
    );
  else report.append(el("p", "尚无数据集导出记录"));
  if (m.state === "stopped") {
    report.append(
      el("p", "在录制电脑运行，确认域号空闲后恢复播放。"),
      el("code", sel.replay_command),
    );
  }
  if (d.replay_enabled && m.state === "stopped") {
    const bar = panel(root, "隔离传感器回放");
    const add = (label, node) => {
      const field = el("label", label);
      field.append(node);
      bar.append(field);
    };
    const kind = el("select");
    for (const k of ["navigation", "vision"]) kind.append(opt(k, k));
    kind.value = replaySettings.kind;
    kind.onchange = () => (replaySettings.kind = kind.value);
    add("输入", kind);
    const fault = el("select");
    fault.append(opt("", "从头播放"));
    (sel.faults || []).forEach((f) => fault.append(opt(f.id, f.reason)));
    fault.value = replaySettings.fault;
    fault.onchange = () => (replaySettings.fault = fault.value);
    add("故障位置", fault);
    for (const [key, label] of [
      ["domain", "本机独立 DDS 域"],
      ["rate", "速度倍率"],
    ]) {
      const n = el("input");
      n.type = "number";
      n.min = key === "domain" ? "1" : "0.1";
      n.value = replaySettings[key];
      n.oninput = () => (replaySettings[key] = Number(n.value));
      add(label, n);
    }
    for (const [action, label] of [
      ["play", "载入并暂停"],
      ["resume", "播放"],
      ["pause", "暂停"],
      ["rate", "应用倍率"],
      ["end-playback", "停止回放"],
    ]) {
      const b = button(label, () =>
        recordButton(action, {
          ...replaySettings,
          robot: m.robot,
          session: m.session,
        }),
      );
      b.disabled = action === "play" ? d.playing : !d.playing;
      bar.append(b);
    }
  }
}
