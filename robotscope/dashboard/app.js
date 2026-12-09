"use strict";
const $ = (id) => document.getElementById(id);
const el = (tag, text, cls) => {
  const n = document.createElement(tag);
  if (text !== undefined) n.textContent = text;
  if (cls) n.className = cls;
  return n;
};
const ui = {
  tab: "overview",
  rows: [],
  events: [],
  incidents: [],
  artifacts: [],
  sessions: [],
  devices: new Set(),
  stream: null,
  status: {},
  ticket: 0,
  cursor: null,
  position: null,
  playback: null,
  chart: "cpu",
  detail: null,
};
const num = (n, digits = 1) =>
  Number.isFinite(n) ? n.toFixed(digits) : "Unavailable";
const mib = (n) => num(Number.isFinite(n) ? n / 1048576 : null);
const pair = (a, b) => (a ?? "Unavailable") + " / " + (b ?? "Unavailable");
const ts = (n) =>
  n ? new Date(n).toLocaleString("zh-CN", { hour12: false }) : "—";
const opt = (v, t) => {
  const o = el("option", t);
  o.value = v;
  return o;
};
const live = () => $("mode").value === "live";
function filters() {
  const f = {
    session: $("session").value,
    device: $("device").value,
    pid: $("pid").value,
    level: $("level").value,
  };
  for (const k of ["from", "to"])
    if ($(k).value) f[k] = new Date($(k).value).getTime();
  return Object.fromEntries(
    Object.entries(f).filter(([, v]) => v !== "" && v != null),
  );
}
async function api(endpoint, args = {}) {
  const res = await fetch("/api/" + endpoint + "?" + new URLSearchParams(args));
  const data = await res.json();
  if (!res.ok) throw Error(data.error || res.statusText);
  return data;
}
function panel(parent, title) {
  const n = el("section", undefined, "panel");
  n.append(el("h2", title));
  parent.append(n);
  return n;
}
function table(parent, heads, rows) {
  if (!rows.length) {
    parent.append(el("p", "暂无符合条件的记录", "hint"));
    return;
  }
  const outer = el("div", undefined, "scroller"),
    t = el("table"),
    h = t.createTHead().insertRow();
  heads.forEach((x) => h.append(el("th", x)));
  const b = t.createTBody();
  rows.forEach((r) => {
    const tr = b.insertRow();
    r.forEach((v) => {
      const td = tr.insertCell();
      if (v instanceof Node) td.append(v);
      else td.textContent = v ?? "Unavailable";
    });
  });
  outer.append(t);
  parent.append(outer);
}
function button(label, fn) {
  const b = el("button", label);
  b.onclick = fn;
  return b;
}
function pretty(parent, value) {
  parent.append(el("pre", JSON.stringify(value ?? "Unavailable", null, 2)));
}
function selectedRows() {
  const f = filters();
  return ui.rows
    .filter(
      (r) =>
        r.kind === "sample" &&
        (!f.device || r.device === f.device) &&
        (!f.pid ||
          (r.data.processes || []).some((p) => p.pid === Number(f.pid))) &&
        (!f.from || r.received_ms >= f.from) &&
        (!f.to || r.received_ms <= f.to),
    )
    .sort((a, b) => a.id - b.id);
}
function metric(r, key) {
  const d = r.data;
  if (key === "cpu") return d.system?.cpu_pct;
  if (key === "mem") return d.system?.mem_pct;
  if (key === "rtt") return d.agent?.rtt_ms;
  if (key === "inference")
    return Object.values(d.ros?.vision || {})[0]?.inference_ms;
  const p =
    (d.processes || []).find((x) => x.pid === Number($("pid").value)) ||
    (d.processes || [])[0];
  return key === "rss"
    ? p?.rss != null
      ? p.rss / 1048576
      : null
    : p?.fd?.count;
}
function chart(parent, rows) {
  const p = panel(parent, "资源趋势"),
    head = el("div", undefined, "panelhead");
  const options = {
    cpu: "CPU 利用率 · %",
    mem: "内存使用率 · %",
    rtt: "心跳 RTT · ms",
    rss: "进程 RSS · MiB",
    fd: "进程 FD · 个",
    inference: "推理调用 · ms",
  };
  const sel = el("select");
  Object.entries(options).forEach(([k, v]) => sel.append(opt(k, v)));
  sel.value = ui.chart;
  sel.onchange = () => {
    ui.chart = sel.value;
    render();
  };
  const latest = rows.at(-1);
  const source = rows.filter(
    (r) => r.device === latest?.device && r.instance === latest?.instance,
  );
  head.append(
    el(
      "span",
      (latest?.device || "—") + " · " + source.length + " 个采样点",
      "hint",
    ),
    sel,
  );
  p.append(head);
  const c = el("canvas", undefined, "chart");
  c.setAttribute("aria-label", options[ui.chart]);
  p.append(c);
  const w = Math.max(280, c.clientWidth),
    h = 200;
  c.width = w * devicePixelRatio;
  c.height = h * devicePixelRatio;
  const ctx = c.getContext("2d");
  ctx.scale(devicePixelRatio, devicePixelRatio);
  const values = source.map((r) => [r.received_ms, metric(r, ui.chart)]);
  const nums = values.map((v) => v[1]).filter(Number.isFinite);
  const max = ["mem", "cpu"].includes(ui.chart)
    ? 100
    : Math.max(1, ...nums) * 1.1;
  const x0 = values[0]?.[0] || 0,
    x1 = values.at(-1)?.[0] || x0 + 1;
  ctx.font = "11px sans-serif";
  ctx.fillStyle = "#acbdc7";
  for (let i = 0; i < 5; i++) {
    const y = 12 + i * 38;
    ctx.strokeStyle = "#304351";
    ctx.beginPath();
    ctx.moveTo(40, y);
    ctx.lineTo(w - 10, y);
    ctx.stroke();
    ctx.fillText(num((max * (4 - i)) / 4, max < 10 ? 1 : 0), 3, y + 4);
  }
  ctx.strokeStyle = "#5fe0b1";
  ctx.lineWidth = 2;
  ctx.beginPath();
  let pen = false;
  for (const [time, value] of values) {
    if (!Number.isFinite(value)) {
      pen = false;
      continue;
    }
    const x = 40 + ((w - 50) * (time - x0)) / Math.max(1, x1 - x0),
      y = 164 - (152 * value) / max;
    if (pen) ctx.lineTo(x, y);
    else ctx.moveTo(x, y);
    pen = true;
  }
  ctx.stroke();
  if (!nums.length) ctx.fillText("等待可用样本", 48, 94);
  if (values.length) {
    [x0, x1].forEach((t, i) =>
      ctx.fillText(
        new Date(t).toLocaleTimeString("zh-CN"),
        i ? w - 68 : 40,
        188,
      ),
    );
  }
}
function stopPlayback() {
  clearInterval(ui.playback);
  ui.playback = null;
}
function replayBar(root, rows, index) {
  const bar = el("div", undefined, "replay");
  const label = el("label", "历史采样");
  const slider = el("input");
  slider.type = "range";
  slider.min = 0;
  slider.max = rows.length - 1;
  slider.value = index;
  const stamp = el("span", ts(rows[index].received_ms), "hint");
  slider.oninput = () => {
    stamp.textContent = ts(rows[Number(slider.value)].received_ms);
  };
  slider.onchange = () => {
    stopPlayback();
    ui.position = Number(slider.value);
    render();
  };
  label.append(slider);
  bar.append(
    label,
    stamp,
    button(ui.playback ? "暂停回放" : "逐条播放", () => {
      if (ui.playback) stopPlayback();
      else {
        ui.position = index === rows.length - 1 ? 0 : index;
        ui.playback = setInterval(() => {
          if (++ui.position >= rows.length - 1) {
            ui.position = rows.length - 1;
            stopPlayback();
          }
          render();
        }, 1000);
      }
      render();
    }),
  );
  root.append(bar);
}
function render() {
  const root = $("view");
  root.replaceChildren();
  if (ui.tab === "collection") {
    renderCollection(root);
    return;
  }
  const available = selectedRows();
  const index = Math.min(
    ui.position ?? available.length - 1,
    available.length - 1,
  );
  const rows = live() ? available : available.slice(0, index + 1),
    last = rows.at(-1),
    d = last?.data || {},
    s = d.system || {},
    a = d.agent || {},
    h = d.hardware || {};
  if (!live() && available.length) replayBar(root, available, index);
  const ps = (d.processes || []).filter(
    (p) => !$("pid").value || p.pid === Number($("pid").value),
  );
  const keys = (parent, obj) =>
    table(
      parent,
      ["指标", "值"],
      Object.entries(obj || {}).map(([k, v]) => [
        k,
        typeof v === "object" && v !== null ? JSON.stringify(v) : v,
      ]),
    );
  if (ui.tab === "overview") {
    const cards = el("div", undefined, "cards");
    root.append(cards);
    for (const [label, val, unit] of [
      ["系统 CPU", num(s.cpu_pct), "% · 全部核心"],
      ["可用内存", mib(s.mem_available), "MiB"],
      ["心跳往返", num(a.rtt_ms, 0), "ms · Agent 本地时钟"],
      ["监控进程", d.processes?.length ?? "—", "个 · 当前设备"],
    ]) {
      const c = el("div", undefined, "card");
      c.append(
        el("label", label),
        el("strong", val, label === "系统 CPU" ? "accent" : ""),
        el("span", unit, "hint"),
      );
      cards.append(c);
    }
    chart(root, rows);
    const split = el("div", undefined, "split");
    root.append(split);
    const cpu = panel(split, "CPU 核心");
    table(
      cpu,
      ["核心", "利用率 (%)", "频率 (MHz)"],
      (s.cores || []).map((v) => [
        v.name,
        num(v.pct),
        num(v.khz == null ? null : v.khz / 1000, 0),
      ]),
    );
    keys(panel(split, "设备与采集"), {
      当前设备: last?.device,
      硬件: d.metadata?.model,
      操作系统: d.metadata?.os,
      内核: d.metadata?.kernel,
      "负载 1/5/15 分钟": s.load,
      "可用磁盘 (GiB)": num(
        Number.isFinite(s.filesystem?.available)
          ? s.filesystem.available / 2 ** 30
          : null,
      ),
      "Swap 可用 (MiB)": mib(s.swap_free),
      "队列积压 / 丢弃": [a.queue_depth, a.queue_dropped],
      "采集耗时 (ms)": num(a.collect_ms),
      "周期抖动 (ms)": num(a.jitter_ms),
    });
    table(
      panel(root, "温度与磁盘 I/O").appendChild(el("div")),
      ["温区", "温度 (°C)"],
      (h.temperatures || []).map((t) => [t.zone, num(t.celsius)]),
    );
    table(
      root.lastChild,
      ["块设备", "累计读取 (MiB)", "累计写入 (MiB)"],
      (s.disks || []).map((x) => [
        x.name,
        mib(x.read_bytes),
        mib(x.write_bytes),
      ]),
    );
  } else if (ui.tab === "process") {
    chart(root, rows);
    table(
      panel(root, "进程资源"),
      [
        "PID / PPID",
        "名称",
        "状态",
        "启动 tick",
        "CPU %",
        "RSS MiB",
        "VmSize MiB",
        "线程",
        "FD",
        "读 / 写 MiB",
        "小 / 大缺页",
      ],
      ps.map((p) => [
        pair(p.pid, p.ppid),
        p.name,
        p.state,
        p.start_ticks,
        num(p.cpu_pct),
        mib(p.rss),
        mib(p.vsize),
        p.threads,
        p.fd?.count,
        mib(p.io?.read_bytes) + " / " + mib(p.io?.write_bytes),
        pair(p.minor_faults, p.major_faults),
      ]),
    );
    table(
      panel(root, "线程与调度"),
      [
        "PID",
        "TID",
        "名称",
        "状态",
        "CPU %",
        "策略 / 优先级",
        "主动 / 被动切换",
      ],
      ps.flatMap((p) =>
        (p.tasks || []).map((t) => [
          p.pid,
          t.tid,
          t.name,
          t.state,
          num(t.cpu_pct),
          pair(t.policy, t.priority),
          pair(
            t.context?.voluntary_ctxt_switches,
            t.context?.nonvoluntary_ctxt_switches,
          ),
        ]),
      ),
    );
    table(
      panel(root, "描述符类型"),
      ["PID", "类型统计", "采样年龄 (ms)"],
      ps.map((p) => [
        p.pid,
        JSON.stringify(p.fd?.types || p.fd?.reason),
        p.fd?.age_ms,
      ]),
    );
  } else if (ui.tab === "network") {
    table(
      panel(root, "网络接口"),
      [
        "接口",
        "地址",
        "状态",
        "接收 / 发送 KiB/s",
        "收 / 发包",
        "错误 RX/TX",
        "丢弃 RX/TX",
      ],
      (d.network?.interfaces || []).map((n) => [
        n.name,
        (n.ips || []).join(", "),
        n.state,
        num(n.rx_Bps == null ? null : n.rx_Bps / 1024) +
          " / " +
          num(n.tx_Bps == null ? null : n.tx_Bps / 1024),
        pair(n.rx_packets, n.tx_packets),
        pair(n.rx_errors, n.tx_errors),
        pair(n.rx_drops, n.tx_drops),
      ]),
    );
    keys(panel(root, "遥测链路"), { ...a, payload_Bps: last?.payload_Bps });
    keys(panel(root, "TCP / UDP 状态计数"), d.network?.sockets);
  } else if (ui.tab === "robot") {
    const ros = d.ros || {};
    if (!ros.available)
      root.append(
        el(
          "p",
          "ROS 2 · Unavailable · " + (ros.reason || "等待适配器"),
          "hint",
        ),
      );
    const hardware = panel(root, "NPU 与 GPU");
    table(
      hardware,
      ["设备", "频率 MHz", "驱动负载 %", "数据来源或原因"],
      [
        ["NPU", h.npu],
        ["GPU", h.gpu],
      ].map(([name, x]) => [
        name,
        num(Number.isFinite(x?.hz) ? x.hz / 1e6 : null),
        num(x?.load_pct),
        x?.reason || x?.source,
      ]),
    );
    keys(hardware, {
      "NPU 厂商逐核读数": h.npu?.vendor_core_load,
      逐核读数状态:
        h.npu?.vendor_reason ||
        (h.npu?.vendor_core_load ? "已读取" : h.npu?.reason),
      冷却设备: h.cooling,
      内核驱动异常: h.driver_faults ?? h.driver_faults_reason,
    });
    const vision = panel(root, "视觉推理与相机接收");
    table(
      vision,
      ["话题", "输入 FPS", "输出 FPS", "推理 ms", "P50 ms", "P95 ms", "P99 ms"],
      Object.entries(ros.vision || {}).map(([topic, v]) => [
        topic,
        num(v.input_fps),
        num(v.detection_fps),
        num(v.inference_ms),
        num(v.inference_p50_ms),
        num(v.inference_p95_ms),
        num(v.inference_p99_ms),
      ]),
    );
    if (Object.keys(ros.vision || {}).length) {
      const stages = el("details");
      stages.append(el("summary", "查看各阶段耗时与队列指标"));
      pretty(stages, ros.vision);
      vision.append(stages);
    }
    keys(panel(root, "任务、停车反馈与 TF"), ros.values);
    table(
      panel(root, "传感器与话题频率"),
      ["话题", "接收 Hz", "间隔 ms", "距上次 s", "超时"],
      Object.entries(ros.rates || {}).map(([k, v]) => [
        k,
        num(v.hz),
        num(v.interval_ms),
        v.age_s,
        v.timeout ? "是" : "否",
      ]),
    );
    keys(panel(root, "节点与接口"), {
      nodes: ros.graph?.nodes,
      services: ros.graph?.services,
      actions: ros.graph?.actions,
    });
    keys(panel(root, "话题端点与 QoS"), ros.graph?.topics);
  } else if (ui.tab === "events") {
    const f = filters();
    const ev = ui.events.filter(
      (e) =>
        (!f.level || e.level === f.level) &&
        (!f.device || e.device === f.device) &&
        (!f.pid || e.pid === Number(f.pid)) &&
        (!f.from || e.at_ms >= f.from) &&
        (!f.to || e.at_ms <= f.to),
    );
    table(
      panel(root, "事件时间线"),
      ["接收时间", "设备", "等级", "事件", "关联 PID", "线索"],
      ev.map((e) => [
        ts(e.at_ms),
        e.device,
        e.level,
        e.type,
        e.pid ?? "—",
        e.detail,
      ]),
    );
  } else if (ui.tab === "history") {
    table(
      panel(root, "运行会话"),
      ["开始", "结束", "会话", "状态", "结束原因"],
      ui.sessions.map((s) => [
        ts(s.started_ms),
        ts(s.ended_ms),
        button(s.id.slice(0, 12), () => {
          switchMode("history", s.id);
        }),
        s.state,
        s.reason,
      ]),
    );
    chart(root, rows);
  } else {
    table(
      panel(root, "故障记录"),
      ["触发时间", "设备", "状态", "触发线索", "事件编号"],
      ui.incidents.map((i) => [
        ts(i.at_ms),
        i.device,
        i.state,
        JSON.parse(i.triggers)
          .map((e) => e.type)
          .join(", "),
        button(i.incident_id.slice(0, 12), async () => {
          ui.detail = await api("incident", {
            ...filters(),
            id: i.incident_id,
          });
          render();
        }),
      ]),
    );
    if (ui.detail) {
      const i = ui.detail,
        p = panel(root, "故障窗口 · " + i.incident_id.slice(0, 12));
      const coverage = i.coverage;
      if (coverage) {
        const seconds = (ms) => num(Number.isFinite(ms) ? ms / 1000 : null, 3);
        p.append(
          el(
            "p",
            "已保留 " +
              coverage.records +
              " 条记录 · 首次触发前 " +
              seconds(coverage.pre_ms) +
              " 秒 · 最后触发后 " +
              seconds(coverage.post_ms) +
              " 秒",
          ),
        );
      }
      if (i.clues?.length) {
        p.append(el("h3", "核查线索"));
        const list = el("ul");
        for (const clue of i.clues) list.append(el("li", clue));
        p.append(list);
      }
      table(
        p,
        ["记录编号", "时间", "类别", "状态与日志"],
        i.records.map((r) => [
          r.id,
          ts(r.received_ms),
          r.kind,
          r.events.map((e) => e.type + " " + e.detail).join(" | "),
        ]),
      );
      if (i.more)
        p.append(
          button("下一页故障样本", async () => {
            ui.detail = await api("incident", {
              ...filters(),
              id: i.incident_id,
              after: i.records.at(-1).id,
            });
            render();
          }),
        );
      const data = el("details");
      data.append(el("summary", "查看窗口内的原始采样"));
      pretty(data, i.records);
      p.append(data);
      pretty(p, { triggers: JSON.parse(i.triggers), artifacts: i.artifacts });
    }
    table(
      panel(root, "诊断归档"),
      ["时间", "设备", "工具", "文件"],
      ui.artifacts.map((v) => [ts(v.at_ms), v.device, v.tool, v.path]),
    );
  }
  if (!live()) {
    const acts = el("div", undefined, "actions");
    acts.append(
      button("更早的样本", () => {
        if (ui.rows.length) {
          ui.cursor = Math.min(...ui.rows.map((r) => r.id));
          reload();
        }
      }),
      button("最近样本", () => {
        ui.cursor = null;
        reload();
      }),
    );
    root.append(acts);
  }
  $("footer").textContent = last
    ? "设备 " +
      last.device +
      " · 设备时间 " +
      ts(d.wall_ms) +
      " · 服务端接收 " +
      ts(last.received_ms) +
      " · #" +
      last.seq
    : "等待所选范围内的数据";
  if (live() && last) {
    const tail = ui.rows
      .filter((r) => r.device === last.device && r.instance === last.instance)
      .at(-1);
    const stale =
      ui.status.server_ms - last.received_ms >
      Math.max(5000, 3 * (d.metadata?.interval_ms || 1000));
    if (tail?.kind === "stopped" || tail?.kind === "disconnected" || stale)
      $("footer").prepend(
        tail?.kind === "stopped"
          ? "设备已停止 · "
          : tail?.kind === "disconnected"
            ? "连接已断开 · "
            : "样本已过期 · ",
      );
  }
}
function addDevice(name) {
  if (!ui.devices.has(name)) {
    ui.devices.add(name);
    $("device").append(opt(name, name));
  }
}
function reload(reset = false) {
  stopPlayback();
  ui.position = null;
  if (reset) {
    ui.cursor = null;
    ui.detail = null;
  }
  const ticket = ++ui.ticket,
    f = filters();
  if (ui.cursor) f.before = ui.cursor;
  const apply = async () => {
    const [rows, ev, inc, art, devices] = await Promise.all(
      ["records", "events", "incidents", "artifacts", "devices"].map((k) =>
        api(k, k === "records" ? { ...f, kind: "sample" } : f),
      ),
    );
    if (ticket !== ui.ticket) return;
    const combined = live()
      ? [...rows, ...ui.rows.filter((r) => r.session === f.session)]
      : rows;
    ui.rows = [...new Map(combined.map((r) => [r.id, r])).values()]
      .sort((a, b) => a.id - b.id)
      .slice(-240);
    ui.events = ev;
    ui.incidents = inc;
    ui.artifacts = art;
    devices.forEach((d) => addDevice(d.device));
    render();
  };
  apply().catch((e) => {
    $("notice").textContent = e.message;
    render();
  });
}
let redraw = null;
function scheduleRender() {
  if (redraw !== null) return;
  redraw = setTimeout(() => {
    redraw = null;
    render();
  }, 200);
}
function connect() {
  ui.stream?.close();
  if (!live()) return;
  const stream = new EventSource("/api/live");
  ui.stream = stream;
  stream.onmessage = (e) => {
    const r = JSON.parse(e.data);
    if (r.session !== ui.status.session) {
      location.reload();
      return;
    }
    addDevice(r.device);
    if (!ui.rows.some((v) => v.id === r.id)) ui.rows.push(r);
    ui.rows = ui.rows.slice(-240);
    for (const item of r.events)
      if (
        !ui.events.some(
          (v) =>
            v.id === r.id && v.type === item.type && v.detail === item.detail,
        )
      )
        ui.events.unshift({
          ...item,
          id: r.id,
          at_ms: r.received_ms,
          device: r.device,
        });
    ui.events = ui.events.slice(0, 500);
    if (ui.tab !== "incidents" || !ui.detail) scheduleRender();
  };
  stream.onerror = () => {
    $("connection").textContent = "实时连接重试中";
  };
}
function switchMode(mode, sid) {
  $("mode").value = mode;
  $("session").disabled = live();
  if (sid) $("session").value = sid;
  else if (live()) $("session").value = ui.status.session;
  ui.rows = [];
  ui.events = [];
  reload(true);
  connect();
}
async function status() {
  const previous = ui.status.session;
  ui.status = await api("status");
  if (live() && previous && previous !== ui.status.session) location.reload();
  const w = ui.status.storage;
  $("connection").textContent = live()
    ? w?.state === "DEGRADED"
      ? "存储降级"
      : "实时监控"
    : "历史回放";
  $("connection").classList.toggle("warn", w?.state === "DEGRADED");
  $("notice").textContent = w?.error || "";
}
async function start() {
  await status();
  if (ui.status.mode === "history") {
    $("mode").value = "history";
    $("mode").options[0].disabled = true;
  }
  try {
    ui.sessions = await api("sessions");
  } catch (e) {
    $("notice").textContent = e.message;
  }
  if (ui.status.session && !ui.sessions.some((s) => s.id === ui.status.session))
    ui.sessions.unshift({ id: ui.status.session, state: "running" });
  ui.sessions.forEach((s) => $("session").append(opt(s.id, s.id.slice(0, 12))));
  switchMode($("mode").value, ui.status.session);
  await status();
  setInterval(() => {
    if (ui.tab === "collection") loadCollection();
    status().catch(() => {
      $("connection").textContent = "服务未连接";
    });
    if (
      live() &&
      (ui.tab === "history" || (ui.tab === "incidents" && !ui.detail))
    )
      reload();
  }, 3000);
}
document.querySelectorAll("nav button").forEach(
  (b) =>
    (b.onclick = () => {
      document.querySelector("nav .selected")?.classList.remove("selected");
      b.classList.add("selected");
      ui.tab = b.dataset.tab;
      if (ui.tab === "collection") loadCollection();
      ui.detail = null;
      $("heading").textContent = b.textContent;
      reload();
      render();
    }),
);
$("mode").onchange = () => switchMode($("mode").value);
["device", "session", "pid", "level", "from", "to"].forEach(
  (k) =>
    ($(k).onchange = () => {
      ui.rows = [];
      reload(true);
    }),
);
window.addEventListener("resize", render);
start().catch((e) => {
  $("notice").textContent = e.message;
});
