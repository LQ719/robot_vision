import { npuDetails } from "../core/quality.js";
import { S } from "../core/store.js";
import {
  metric,
  reasonText,
  names,
  fmt,
  valid,
  mib,
  gib,
  rate,
  clock,
  scale,
  maximum,
  continuous,
  counterRate,
  levelTone,
} from "../core/metrics.js";
import {
  el,
  panel,
  kv,
  note,
  button,
  set,
  select,
  cards,
  drawer,
  raw,
  badge,
} from "../components/ui.js";
import { table } from "../components/tables.js";
import { plot, line, options } from "../components/charts.js";

function matrixStatus(c) {
  const { data: d, live, last, tail, stale } = c,
    ros = d.ros || {},
    graph = ros.graph || {};
  const status = (name, value, tone = "muted") => [name, value, tone];
  function sensor(name, topic) {
    if (!ros.available)
      return status(
        name,
        ros.reason === "adapter disabled" ? "观察器未启用" : "缺少观测",
      );
    const channel = ros.rates?.[topic];
    if (channel?.timeout) return status(name, "接收超时", "warn");
    if (valid(channel?.hz) || channel?.received > 0)
      return status(name, "已收到消息", "good");
    return status(
      name,
      graph.topics?.[topic]?.publisher_count ? "已发现发布者" : "未发现发布者",
    );
  }
  const observer = ros.available
    ? status("ROS 2 观察器", "快照可用", "good")
    : status("ROS 2 观察器", reasonText(ros.reason));
  const cam = Object.entries(graph.topics || {}).some(
    ([, v]) => v.publisher_count && v.types?.some((t) => /Image$/.test(t)),
  );
  const vision = Object.keys(ros.vision || {}).length;
  const store = S.status.storage;
  const failure = d.events?.find((e) => e.type === "collector_error");
  return [
    status(
      "Linux Agent",
      !last
        ? "等待采样"
        : failure
          ? "采集失败"
          : !live
            ? "已记录样本"
            : tail?.kind === "stopped"
              ? "已停止"
              : stale
                ? "样本过期"
                : d.agent?.state === "DEGRADED"
                  ? "采集降级"
                  : "已采样",
      failure
        ? "error"
        : last
          ? stale || d.agent?.state === "DEGRADED"
            ? "warn"
            : "info"
          : "muted",
    ),
    status(
      "遥测连接",
      live
        ? tail?.kind === "disconnected"
          ? "Agent 已断开"
          : S.connection
        : "归档记录",
      live && S.connection === "SSE 已连接" ? "good" : "info",
    ),
    status(
      "SQLite 存储",
      live
        ? store?.state === "RUNNING"
          ? "写入正常"
          : store?.state === "DEGRADED"
            ? "存储降级"
            : "等待状态"
        : "读取历史",
      store?.state === "DEGRADED" ? "error" : live ? "good" : "info",
    ),
    observer,
    status(
      "相机输入",
      !ros.available ? "缺少观测" : cam ? "图像发布者已发现" : "未发现图像端点",
      cam ? "info" : "muted",
    ),
    status(
      "视觉推理",
      vision ? "已有结果" : ros.available ? "未收到结果" : "缺少观测",
      vision ? "info" : "muted",
    ),
    sensor("激光雷达", "/scan"),
    sensor("IMU", "/imu"),
    sensor("里程计", "/odom"),
    status(
      "自主探索",
      ros.values?.["/exploration/status"]?.state || "未收到任务状态",
      ros.values?.["/exploration/status"] ? "info" : "muted",
    ),
    status(
      "传感器录制",
      !live
        ? "请查关联采集会话"
        : S.status.recording?.running
          ? "本机录制中"
          : S.status.recording?.enabled
            ? "控制已启用"
            : "控制未启用",
      S.status.recording?.running ? "good" : "muted",
    ),
  ];
}
function trend(c, key, label) {
  const current = line(c.rows, label, (r) => metric(r, key));
  const history = S.trend;
  if (!c.live || !history?.metrics?.[key] || !c.rows.length) return current;
  const points = [],
    rawFrom = c.rows[0].received_ms,
    span = history.to - history.from + 1;
  const breaks = new Set(history.breaks?.[key] || []);
  let previous = null;
  for (const [bucket, pair] of Object.entries(history.metrics[key])) {
    if (
      breaks.has(Number(bucket)) ||
      (previous !== null && Number(bucket) > previous + 1)
    )
      points.push(null);
    for (const p of [...pair].sort((a, b) => a[0] - b[0]))
      if (p[0] < rawFrom && p[0] >= c.bounds.from && p[0] <= c.time) {
        if (breaks.has(Number(bucket))) points.push(null);
        points.push(p);
      }
    if (breaks.has(Number(bucket))) points.push(null);
    previous = Number(bucket);
  }
  if (points.length && rawFrom - points.at(-1)?.[0] > (span / 96) * 2)
    points.push(null);
  return { label, points: points.concat(current.points) };
}
export function overview(root, actions) {
  let current,
    choice = "resource",
    disk = "";
  function inspect(title, fn) {
    if (!current) return;
    const snapshot = current;
    drawer(title, (b) => {
      const p = panel(b, "当前采样 · " + clock(snapshot.last?.received_ms), 12);
      kv(p)(fn(snapshot));
      raw(p, "查看原始采样", () => snapshot.last);
    });
  }
  const card = cards(root, [
    [
      "系统 CPU",
      "process",
      "blue",
      () => {
        inspect("系统 CPU · 各核采样", (c) => [
          ["系统 CPU", fmt(c.data.system?.cpu_pct) + " %"],
          ...(c.data.system?.cores || []).map((v) => [
            v.name,
            fmt(v.pct) +
              " % · " +
              fmt(scale(v.khz, 1000)) +
              " MHz · 降频计数 " +
              fmt(v.throttle_count, 0),
          ]),
        ]);
      },
    ],
    [
      "内存使用",
      "memory",
      "purple",
      () => {
        type.value = choice = "memory";
        refresh(current);
      },
    ],
    [
      "NPU 平均核心负载",
      "robot",
      "teal",
      () => {
        S.robotTab = "hw";
        actions.navigate("robot");
      },
    ],
    [
      "最高温度",
      "temp",
      "amber",
      () =>
        inspect("温区读数", (c) =>
          (c.data.hardware?.temperatures || []).map((t) => [
            t.zone,
            fmt(t.celsius) + " °C",
          ]),
        ),
    ],
    ["非回环吞吐", "network", "blue", () => actions.navigate("network")],
    ["心跳 RTT", "pulse", "pink", () => actions.navigate("network")],
  ]);
  const resource = panel(root, "资源趋势", 7),
    type = select(
      "总览指标",
      [
        ["resource", "CPU / 内存"],
        ["memory", "内存容量"],
        ["freq", "各核频率"],
        ["load", "系统负载"],
        ["accelerator", "NPU / GPU"],
        ["io", "磁盘 I/O"],
      ],
      (v) => {
        choice = v;
        refresh(current);
      },
    );
  const chooseDisk = select("块设备", [], (v) => {
    disk = v;
    refresh(current);
  });
  chooseDisk.hidden = true;
  resource.firstChild.append(type, chooseDisk);
  let graph = plot(resource, { area: true, max: 100 }),
    oldChoice = "resource";
  const corePanel = panel(root, "CPU 核心", 5, "当前采样 · 独立核心"),
    cores = el("div", "core-grid");
  corePanel.append(cores);
  const statePanel = panel(root, "机器人运行状态", 7),
    matrix = el("div", "matrix");
  statePanel.append(matrix);
  const warning = panel(root, "最近异常", 5);
  warning.firstChild.append(
    button("查看全部事件", () => actions.navigate("events"), "link"),
  );
  const warnings = table(warning, ["接收时间", "等级", "观测事件", "PID"], {
    limit: 4,
    empty: "此观测范围暂无警告或错误",
  });
  const resources = panel(root, "硬件与采集", 6),
    hardware = kv(resources);
  const disksPanel = panel(root, "磁盘与温区", 6),
    disks = table(disksPanel, ["块设备", "累计读取 MiB", "累计写入 MiB"], {
      limit: 4,
    }),
    temps = table(disksPanel, ["温区", "温度 °C"], { limit: 4 });
  function refresh(c) {
    if (!c) return;
    current = c;
    const d = c.data,
      s = d.system || {},
      a = d.agent || {},
      h = d.hardware || {},
      m = d.metadata || {};
    const time = clock(c.last?.received_ms),
      stamp = "接收 " + time;
    const values = (k) => {
      const p = [];
      let last;
      for (const r of c.rows) {
        if (last && !continuous(last, r)) p.push(null);
        p.push(metric(r, k));
        last = r;
      }
      return p;
    };
    const currentRecord = { data: d };
    const rx = metric(currentRecord, "rx"),
      tx = metric(currentRecord, "tx"),
      temp = metric(currentRecord, "temp");
    card([
      [
        fmt(s.cpu_pct),
        "%",
        "已载峰值 " + fmt(maximum(values("cpu"))) + "%",
        values("cpu"),
        stamp,
      ],
      [
        fmt(s.mem_pct),
        "%",
        "可用 " + gib(s.mem_available) + " GiB",
        values("mem"),
        stamp,
      ],
      [
        valid(h.npu?.load_pct) ? fmt(h.npu.load_pct, 2) : "不可用",
        valid(h.npu?.load_pct) ? "%" : "",
        valid(h.npu?.hz)
          ? fmt(h.npu.hz / 1e6) +
            " MHz · " +
            (valid(h.npu.load_pct)
              ? "峰核 " + fmt(h.npu.max_core_pct) + "%"
              : h.npu.quality === "legacy_unreliable"
                ? "历史负载不可用"
                : h.npu.reason || "未采集")
          : reasonText(h.npu?.reason),
        values("npu"),
        h.npu?.reason || stamp,
      ],
      [
        fmt(temp),
        "°C",
        (h.temperatures || []).find(
          (t) => valid(t.celsius) && t.celsius === temp,
        )?.zone || "无可读温区",
        values("temp"),
        stamp,
      ],
      [
        valid(rx) && valid(tx) ? fmt((rx + tx) / 1024) : "—",
        "KiB/s",
        "RX " + rate(rx) + " · TX " + rate(tx),
        values("throughput").map((x) => (valid(x) ? x / 1024 : null)),
        stamp,
      ],
      [fmt(a.rtt_ms), "ms", "Agent 本地往返", values("rtt"), stamp],
    ]);
    if (oldChoice !== choice) {
      graph.dispose();
      resource.querySelector(".plot").remove();
      resource.querySelector(".legend").remove();
      graph = plot(resource, {
        unit: {
          resource: "%",
          memory: "GiB",
          freq: "MHz",
          load: "负载",
          accelerator: "%",
          io: "MiB/s",
        }[choice],
        max: ["resource", "accelerator"].includes(choice) ? 100 : null,
        area: true,
      });
      oldChoice = choice;
    }
    chooseDisk.hidden = choice !== "io";
    let lines;
    if (choice === "resource")
      lines = [trend(c, "cpu", "系统 CPU"), trend(c, "mem", "内存使用率")];
    else if (choice === "memory")
      lines = [
        ["used", "已用"],
        ["available", "可用"],
      ].map(([k, l]) => line(c.rows, l, (r) => scale(metric(r, k), 2 ** 30)));
    else if (choice === "load")
      lines = [1, 5, 15].map((v, i) =>
        line(c.rows, v + " 分钟", (r) => r.data?.system?.load?.[i]),
      );
    else if (choice === "accelerator")
      lines = ["npu", "gpu"].map((k) =>
        trend(c, k, k === "npu" ? "NPU 平均核心" : "GPU 驱动"),
      );
    else if (choice === "io") {
      const drives = (s.disks || []).map((v) => v.name);
      if (!drives.includes(disk)) disk = drives[0] || "";
      if (chooseDisk.dataset.ids !== drives.join("|")) {
        chooseDisk.dataset.ids = drives.join("|");
        chooseDisk.replaceChildren(...drives.map((k) => new Option(k, k)));
      }
      chooseDisk.value = disk;
      lines = ["read_bytes", "write_bytes"].map((key, j) => {
        const points = c.rows.map((r, i) => {
          const prev = c.rows[i - 1],
            count = (v) =>
              v?.data?.system?.disks?.find((x) => x.name === disk)?.[key];
          const value = counterRate(prev, r, count(prev), count(r));
          return valid(value) ? [r.received_ms, value / 2 ** 20] : null;
        });
        return { label: j ? "写入" : "读取", points };
      });
    } else
      lines = (s.cores || []).map((core) =>
        line(c.rows, core.name, (r) =>
          scale(
            r.data?.system?.cores?.find((x) => x.name === core.name)?.khz,
            1000,
          ),
        ),
      );
    const cfg = options(c, (t) => actions.jump(t));
    if (c.live && c.rows.length) {
      cfg.from = c.bounds.from;
      cfg.to = c.time;
    }
    graph(lines, cfg);
    const cs = s.cores || [];
    while (cores.children.length > cs.length) cores.lastChild.remove();
    cs.forEach((core, i) => {
      let n = cores.children[i];
      if (!n) {
        n = el("div", "core-cell");
        n.append(el("strong"), el("progress"), el("small"));
        cores.append(n);
      }
      set(n.children[0], core.name + "   " + fmt(core.pct) + " %");
      n.children[1].max = 100;
      n.children[1].hidden = !valid(core.pct);
      if (valid(core.pct)) n.children[1].value = core.pct;
      set(n.children[2], fmt(scale(core.khz, 1000), 0) + " MHz");
      n.title = "降频计数 " + fmt(core.throttle_count, 0);
    });
    matrixStatus(c).forEach(([name, v, tone], i) => {
      let n = matrix.children[i];
      if (!n) {
        n = el("div", "matrix-item");
        const body = el("div");
        body.append(el("strong", "", name), el("small"));
        n.append(el("i"), body);
        matrix.append(n);
      }
      n.firstChild.className = "dot " + tone;
      set(n.lastChild.lastChild, v);
    });
    warnings(
      c.events
        .filter((e) => ["WARN", "ERROR", "FATAL"].includes(e.level))
        .map((e) => [
          clock(e.at_ms),
          badge(e.level, levelTone(e.level)),
          {
            text: names[e.type] || e.type,
            title:
              e.device + " / " + e.instance + " · " + e.type + " · " + e.detail,
            action: () => {
              S.openEvent = e;
              actions.jump(e.at_ms, e.device, e.instance, "events");
            },
          },
          e.pid,
        ]),
    );
    hardware([
      ["设备 / 型号", m.model],
      ...npuDetails(h.npu, c.live),
      ["系统 / 架构", [m.os, m.arch].filter(Boolean).join(" · ")],
      [
        "监控进程 / 已知故障窗口",
        fmt(d.processes?.length, 0) + " / " + c.incidents.length,
      ],
      [
        "GPU 驱动负载 / 频率",
        fmt(h.gpu?.load_pct) + "% / " + fmt(scale(h.gpu?.hz, 1e6)) + " MHz",
      ],
      [
        "磁盘可用 / 总量",
        gib(s.filesystem?.available) +
          " / " +
          gib(s.filesystem?.total) +
          " GiB",
      ],
      [
        "Swap 可用 / 总量",
        mib(s.swap_free) + " / " + mib(s.swap_total) + " MiB",
      ],
      [
        "采集耗时 / 采样周期",
        fmt(a.collect_ms) + " / " + fmt(a.interval_ms) + " ms",
      ],
      [
        "队列积压 / 累计丢弃",
        fmt(a.queue_depth, 0) + " / " + fmt(a.queue_dropped, 0),
      ],
      [
        "冷却设备",
        (h.cooling || [])
          .map((v) => v.name + " " + fmt(v.state, 0) + "/" + fmt(v.max, 0))
          .join(" · ") || "无已报告设备",
      ],
    ]);
    disks(
      (s.disks || []).map((x) => [
        x.name,
        mib(x.read_bytes),
        mib(x.write_bytes),
      ]),
    );
    temps((h.temperatures || []).map((t) => [t.zone, fmt(t.celsius)]));
  }
  return { update: refresh, dispose: () => graph.dispose() };
}
