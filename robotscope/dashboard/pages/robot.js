import { npuDetails } from "../core/quality.js";
import { S } from "../core/store.js";
import {
  fmt,
  ts,
  clock,
  valid,
  scale,
  reasonText,
  metric,
  levelTone,
  continuous,
} from "../core/metrics.js";
import {
  el,
  set,
  panel,
  kv,
  code,
  button,
  select,
  ranks,
  raw,
  note,
  badge,
  svg,
} from "../components/ui.js";
import { table } from "../components/tables.js";
import { plot, line, plane, options } from "../components/charts.js";
const tabs = [
  ["graph", "ROS 2 拓扑"],
  ["sensor", "传感器"],
  ["vision", "视觉推理"],
  ["nav", "导航与任务"],
  ["tf", "TF 与 QoS"],
  ["hw", "NPU / GPU"],
];
const monitoringCommand =
  'robotscope/scripts/run ros --output "${XDG_RUNTIME_DIR:-/tmp}/robotscope-$(id -u)/ros.json"';
function topology(root) {
  let picked = "",
    last = null,
    key = "";
  const box = panel(root, "节点与话题", 7),
    needle = el("input");
  needle.type = "search";
  needle.placeholder = "搜索节点或话题";
  needle.setAttribute("aria-label", "搜索拓扑");
  box.append(needle);
  const sel = select("选择拓扑中心", [], (v) => {
    picked = v;
    draw(last);
  });
  box.append(sel);
  const graph = svg("svg", {
    viewBox: "0 0 630 260",
    class: "graph",
    role: "img",
    "aria-label": "所选拓扑实体的实际端点",
  });
  box.append(graph);
  const meta = note(box, ""),
    ep = table(panel(root, "选中实体的端点", 5), ["方向", "Node", "Topic"], {
      limit: 7,
    });
  const services = table(
    panel(root, "Service 与 Action", 12),
    ["类别", "名称", "类型"],
    { search: true, limit: 7 },
  );
  function draw(g) {
    if (!g) return;
    last = g;
    const topics = g.topics || {},
      filter = needle.value.toLowerCase();
    const choices = [
      ...(g.nodes || []).map((n) => ["Node", n]),
      ...Object.keys(topics).map((n) => ["Topic", n]),
    ]
      .filter(([, name]) => name.toLowerCase().includes(filter))
      .map((pair) => JSON.stringify(pair));
    if (!choices.includes(picked)) picked = choices[0] || "";
    const [role, name] = picked ? JSON.parse(picked) : ["", ""];
    const sig = JSON.stringify(choices);
    if (key !== sig) {
      key = sig;
      sel.replaceChildren(
        ...choices.map((v) => new Option(JSON.parse(v).join(" · "), v)),
      );
    }
    sel.value = picked;
    const edges = [];
    for (const [topic, v] of Object.entries(topics))
      for (const [list, type] of [
        ["publishers", "发布"],
        ["subscribers", "订阅"],
      ])
        for (const p of v[list] || [])
          if (
            (role === "Node" && p.node === name) ||
            (role === "Topic" && topic === name)
          )
            edges.push({
              node: p.node,
              topic,
              type,
              other: role === "Topic" ? p.node : topic,
            });
    ep(
      edges.map((e) => [
        e.type,
        e.node,
        {
          text: e.topic,
          action: () => {
            needle.value = "";
            picked = JSON.stringify(["Topic", e.topic]);
            draw(g);
          },
        },
      ]),
    );
    const ns = [];
    function entity(x, y, text, targetRole, active = false) {
      const group = svg("g", {
        role: "button",
        tabindex: 0,
        "aria-label": text,
      });
      const rect = svg("rect", {
        x: x - 82,
        y: y - 12,
        width: 164,
        height: 24,
        rx: 4,
        stroke: active ? "var(--blue)" : "var(--border)",
        fill: active ? "var(--active)" : "var(--sub)",
      });
      const t = svg("text", { x, y: y + 4, "text-anchor": "middle" });
      t.textContent = text.length > 23 ? "…" + text.slice(-22) : text;
      const title = svg("title");
      title.textContent = text;
      group.append(rect, t, title);
      group.onclick = () => {
        needle.value = "";
        picked = JSON.stringify([targetRole, text]);
        draw(g);
      };
      group.onkeydown = (e) => {
        if (e.key === "Enter") group.onclick();
      };
      ns.push(group);
    }
    if (picked) {
      for (const [i, e] of edges.slice(0, 10).entries()) {
        const leftSide = i % 2 === 0,
          x = leftSide ? 90 : 540,
          y = 27 + Math.floor(i / 2) * 50;
        const out = (role === "Node") === (e.type === "发布"),
          sideX = leftSide ? 172 : 458,
          centerX = leftSide ? 233 : 397;
        const edge = svg("line", {
          x1: out ? centerX : sideX,
          y1: out ? 130 : y,
          x2: out ? sideX : centerX,
          y2: out ? y : 130,
          "marker-end": "url(#ros-arrow)",
          stroke: e.type === "发布" ? "var(--teal)" : "var(--purple)",
        });
        ns.unshift(edge);
        entity(x, y, e.other, role === "Topic" ? "Node" : "Topic");
      }
      entity(315, 130, name, role, true);
    }
    const def = svg("defs"),
      marker = svg("marker", {
        id: "ros-arrow",
        viewBox: "0 0 8 6",
        refX: 7,
        refY: 3,
        markerWidth: 7,
        markerHeight: 6,
        orient: "auto",
      });
    marker.append(
      svg("path", { d: "M0 0L8 3L0 6Z", fill: "var(--secondary)" }),
    );
    def.append(marker);
    graph.replaceChildren(def, ...ns);
    set(
      meta,
      (g.nodes?.length ?? 0) +
        " 个节点 · " +
        Object.keys(topics).length +
        " 个话题 · 已确认 " +
        edges.length +
        " 个相关端点（图中最多 10 个）",
    );
    services([
      ...(g.services || []).map(([n, t]) => ["Service", n, t.join(", ")]),
      ...(g.actions || []).map(([n, t]) => ["Action", n, t.join(", ")]),
    ]);
  }
  needle.oninput = () => draw(last);
  let prev = "";
  return (c) => {
    const g = c.data.ros.graph || {},
      k = JSON.stringify(g);
    if (k !== prev) {
      prev = k;
      draw(g);
    }
  };
}
function sensors(root, bag, actions) {
  const list = table(
    panel(root, "传感器与接收质量", 12),
    [
      "话题",
      "类型",
      "接收 Hz",
      "最近间隔 ms",
      "距接收 s",
      "接收端单调时间 ms",
      "发布者",
      "QoS",
      "DDS 丢失",
      "状态",
    ],
    { search: "搜索传感器" },
  );
  const scan = panel(root, "LaserScan 平面采样", 6),
    scanMsg = note(scan, ""),
    odom = panel(root, "里程计轨迹", 6),
    odomMsg = note(odom, "");
  const laser = plane(scan, true),
    track = plane(odom);
  const imuPanel = panel(
    root,
    "IMU 加速度与角速度",
    6,
    "ROS /imu 消息 · 在传感器自身坐标系内比较三个轴",
  );
  const acc = plot(imuPanel, { unit: "m/s²" }),
    gyro = plot(imuPanel, { unit: "rad/s" });
  const joints = table(
    panel(
      root,
      "关节状态与测量反馈",
      6,
      "/joint_states · 旋转关节 rad、rad/s，移动关节 m、m/s",
    ),
    ["关节", "位置", "速度"],
  );
  bag.push(laser, track, acc, gyro);
  return (c) => {
    const ros = c.data.ros,
      g = ros.graph?.topics || {},
      rates = ros.rates || {},
      v = ros.values || {};
    const chartOptions = options(c, (t) =>
      actions.jump(t, S.device, S.instance, "robot"),
    );
    const axes = (key) =>
      ["X", "Y", "Z"].map((axis, i) =>
        line(c.rows, axis, (r) => {
          const state = r.data?.ros;
          return state?.available && !state.rates?.["/imu"]?.timeout
            ? state.values?.["/imu"]?.[key]?.[i]
            : null;
        }),
      );
    acc(axes("linear_acceleration"), chartOptions);
    gyro(axes("angular_velocity"), chartOptions);
    const joint = rates["/joint_states"]?.timeout
      ? {}
      : v["/joint_states"] || {};
    joints(
      (joint.names || []).map((name, i) => [
        name,
        fmt(joint.positions?.[i], 4),
        fmt(joint.velocities?.[i], 4),
      ]),
    );
    const names = [
      ...new Set([
        ...Object.keys(rates),
        ...Object.keys(g).filter((k) =>
          g[k].types?.some((t) => /sensor_msgs|Odometry/.test(t)),
        ),
      ]),
    ];
    list(
      names.map((k) => {
        const r = rates[k] || {},
          p = g[k] || {},
          q = p.publishers?.[0];
        return [
          k,
          p.types?.join(", "),
          fmt(r.hz),
          fmt(r.interval_ms),
          r.received === 0 ? "—" : fmt(r.age_s),
          fmt(r.last_rx_mono_ms, 0),
          p.publisher_count,
          q ? [q.reliability, q.durability].join(" · ") : "—",
          r.dds_reported_lost ?? "未采集",
          badge(
            r.timeout
              ? "接收超时"
              : r.received === 0
                ? "等待首条"
                : r.hz != null || r.received > 0
                  ? "收到数据"
                  : "仅图发现",
            r.timeout ? "warn" : r.hz != null ? "good" : "info",
          ),
        ];
      }),
    );
    const pts = ros.scan?.points || [],
      area = Math.max(0.1, ...pts.map((p) => Math.hypot(...p)));
    laser(pts, area);
    scan.lastChild.hidden = !pts.length;
    set(
      scanMsg,
      pts.length
        ? ros.scan.frame +
            " · " +
            pts.length +
            " 个采样点 · 半径 " +
            fmt(area) +
            " m"
        : "本快照没有可用的原始距离点，可查看采集会话中的决策雷达。",
    );
    const topic = v["/odom"] ? "/odom" : "/exploration/imu_odom",
      points = [];
    let previous = null;
    for (const r of c.rows) {
      const p = r.data?.ros?.values?.[topic];
      if (
        !p ||
        (previous &&
          (!continuous(previous, r) ||
            p.frame !== previous.data?.ros?.values?.[topic]?.frame))
      )
        points.length = 0;
      if (valid(p?.x) && valid(p?.y)) points.push([p.x, p.y]);
      previous = r;
    }
    track(points);
    odom.lastChild.hidden = !points.length;
    set(
      odomMsg,
      points.length
        ? topic + " · " + (v[topic]?.frame || "帧名未记录") + " · 单位 m"
        : "当前范围未收到里程计位置",
    );
  };
}
function vision(root, bag, actions) {
  let topic = "",
    current;
  const head = panel(root, "视觉结果流", 12),
    chooser = select("视觉结果话题", [], (v) => {
      topic = v;
      draw(current);
    });
  head.firstChild.append(chooser);
  if (["2.1", "3.0", "3.1"].includes(S.status.version))
    head.firstChild.append(
      button("查看独立任务归档", () => actions.navigate("vision"), "link"),
    );
  note(
    head,
    "当前结果未提供可核验的设备、会话、任务与 Trace 同帧锚点，暂无同帧图像证据。",
  );
  const info = kv(head),
    fps = plot(panel(root, "输入与检测输出", 6), { unit: "FPS" }),
    lat = plot(panel(root, "推理延迟", 6), { unit: "ms" });
  bag.push(fps, lat);
  const stages = ranks(panel(root, "本帧阶段耗时", 6, "各项独立计时")),
    last = kv(panel(root, "发布与编码", 6, "上一输出帧的埋点"));
  function draw(c) {
    current = c;
    const ros = c.data.ros,
      keys = Object.keys(ros.vision || {}),
      sig = JSON.stringify(keys);
    if (chooser.dataset.keys !== sig) {
      chooser.dataset.keys = sig;
      chooser.replaceChildren(...keys.map((v) => new Option(v, v)));
    }
    if (!keys.includes(topic)) topic = keys[0] || "";
    chooser.value = topic;
    const f = ros.rates?.[topic]?.timeout ? {} : ros.vision?.[topic] || {},
      o = options(c, (t) => actions.jump(t, S.device, S.instance, "robot"));
    const series = (k, label) =>
      line(c.rows, label, (r) =>
        r.data?.ros?.rates?.[topic]?.timeout
          ? null
          : r.data?.ros?.vision?.[topic]?.[k],
      );
    fps([series("input_fps", "输入"), series("detection_fps", "输出")], o);
    lat(
      [
        series("inference_ms", "本帧"),
        ...[50, 95, 99].map((p) => series("inference_p" + p + "_ms", "P" + p)),
      ],
      o,
    );
    info([
      ["最近结果", topic || "未发现视觉结果流"],
      [
        "结果采样新鲜度",
        ros.rates?.[topic]?.timeout
          ? "接收已超时"
          : valid(ros.rates?.[topic]?.age_s)
            ? fmt(ros.rates[topic].age_s) + " 秒前收到"
            : "暂无接收时刻",
      ],
      ["滚动分位数观测数", fmt(f.inference_samples, 0) + " / 120"],
      [
        "待处理帧 / 本地丢弃",
        fmt(f.queue_length, 0) + " / " + fmt(f.local_dropped, 0),
      ],
      ["本帧检测数量", fmt(f.detection_count, 0)],
      [
        "已载推理错误事件",
        c.events.filter((e) => e.type === "inference_error").length,
      ],
      [
        "图像来源",
        S.status.settings?.preview_enabled
          ? "独立低频 JPEG 已启用"
          : "可在视觉与语义感知查看归档证据",
      ],
    ]);
    stages(
      [
        ["解码", f.decode_ms],
        ["队列等待", f.queue_wait_ms],
        ["预处理", f.preprocess_ms],
        ["推理调用", f.inference_ms],
        ["后处理", f.postprocess_ms],
      ].filter(([, n]) => valid(n)),
      "ms",
    );
    last([
      ["上一输出序号", f.previous_output_sequence],
      ["发布耗时", fmt(f.previous_result_publish_ms) + " ms"],
      ["预览编码耗时", fmt(f.previous_preview_encode_ms) + " ms"],
    ]);
  }
  return draw;
}
function navigation(root) {
  const state = kv(panel(root, "探索与巡检状态", 6)),
    motion = kv(panel(root, "里程计与停车反馈", 6));
  const logs = table(
    panel(root, "状态转换时间线", 12),
    ["接收时间", "类型", "状态与原始线索"],
    { search: true },
  );
  return (c) => {
    const v = c.data.ros.values || {},
      d = v["/exploration/status"] || {},
      p = v["/vision/status"] || {},
      o = v["/odom"] || {};
    state([
      ["探索任务 / Episode", d.decision_episode],
      [
        "当前 / 前一状态",
        [d.state, d.previous_state].map((t) => t ?? "—").join(" / "),
      ],
      [
        "当前拓扑节点 / 路径",
        fmt(d.current_node, 0) + " / " + fmt(d.active_path_id, 0),
      ],
      ["目标坐标", "状态快照未提供目标坐标"],
      [
        "规划尝试 / 成功",
        fmt(d.plan_attempts, 0) + " / " + fmt(d.planning_successes, 0),
      ],
      ["最近规划耗时", fmt(d.last_plan_ms) + " ms"],
      ["任务状态原因", d.reason],
      ["最近错误", d.last_error || "无已报告错误"],
      ["巡检状态", p.state],
      [
        "传感器有效性",
        d.input_ready == null
          ? "未知"
          : d.input_ready
            ? "输入有效"
            : d.input_reason || "输入未就绪",
      ],
    ]);
    motion([
      [
        "里程计状态",
        c.data.ros.rates?.["/odom"]?.timeout
          ? "数据过期，无法确认运动或停车"
          : valid(o.x)
            ? "已收到位姿"
            : "未采集",
      ],
      ["位置 x / y", fmt(o.x) + " / " + fmt(o.y) + " m"],
      ["线速度", fmt(o.linear, 3) + " m/s"],
      ["角速度", fmt(o.angular, 3) + " rad/s"],
      [
        "零速请求",
        d.stop_requested == null
          ? "未采集"
          : d.stop_requested
            ? "已请求"
            : "未请求",
      ],
      ["保护输出", d.guard_state ?? "未采集"],
      ["停车反馈", d.stop_feedback || "未收到反馈"],
      [
        "里程计静止核验",
        c.data.ros.rates?.["/odom"]?.timeout || d.stopped_verified == null
          ? "未知"
          : d.stopped_verified
            ? "里程计核验静止"
            : "尚未核验静止",
      ],
      ["物理停车反馈", "未接入独立反馈"],
    ]);
    logs(
      c.events
        .filter((e) =>
          [
            "task_transition",
            "task_error",
            "stop_feedback_missing",
            "transition_gap",
          ].includes(e.type),
        )
        .map((e) => [ts(e.at_ms), e.type, e.detail]),
    );
  };
}
function qos(root) {
  const frames = table(panel(root, "TF 坐标关系", 5), ["来源", "父帧", "子帧"]),
    endpoints = table(
      panel(root, "端点 QoS", 7),
      ["话题", "角色", "Node", "可靠性", "持久性", "History", "Depth"],
      { search: "搜索 QoS" },
    );
  return (c) => {
    const ros = c.data.ros;
    frames(
      ["/tf", "/tf_static"].flatMap((k) =>
        (ros.values?.[k] || []).map((pair) => [k, ...pair]),
      ),
    );
    endpoints(
      Object.entries(ros.graph?.topics || {}).flatMap(([k, v]) =>
        ["publishers", "subscribers"].flatMap((role) =>
          (v[role] || []).map((e) => [
            k,
            role,
            e.node,
            e.reliability,
            e.durability,
            e.history,
            e.depth,
          ]),
        ),
      ),
    );
  };
}
function hardware(root, bag) {
  const tab = table(panel(root, "加速器驱动", 12), [
    "设备",
    "名称",
    "驱动负载 %",
    "当前 MHz",
    "数据来源",
    "状态 / 原因",
  ]);
  const readings = kv(panel(root, "厂商逐核与驱动日志", 6)),
    g = plot(panel(root, "驱动负载趋势", 6), { max: 100 });
  bag.push(g);
  return (c) => {
    const h = c.data.hardware || {};
    tab(
      ["npu", "gpu"].map((k) => {
        const v = h[k] || {};
        return [
          k.toUpperCase(),
          v.name,
          fmt(v.load_pct),
          fmt(scale(v.hz, 1e6)),
          v.load_source || v.source,
          v.reason || (valid(v.load_pct) ? "已读取" : "未采集"),
        ];
      }),
    );
    readings([
      ...npuDetails(h.npu, c.live),
      ["调频原文（仅诊断）", h.npu?.devfreq_raw || "未记录"],
      [
        "NPU 厂商逐核原始读数",
        h.npu?.vendor_core_load || h.npu?.vendor_reason || "未采集",
      ],
      ["驱动日志", h.driver_faults_reason || "无已登记归档"],
    ]);
    g(
      ["npu", "gpu"].map((k) =>
        line(c.rows, k.toUpperCase(), (r) => metric(r, k)),
      ),
      options(c),
    );
  };
}
export function robot(root, actions) {
  let active = S.robotTab || "graph",
    current,
    render = null,
    key = "",
    bag = [];
  const bar = el("div", "tabs span-12");
  bar.setAttribute("role", "tablist");
  root.append(bar);
  for (const [k, t] of tabs) {
    const b = button(t, () => {
      S.robotTab = active = k;
      update(current);
    });
    b.setAttribute("role", "tab");
    b.dataset.tab = k;
    bar.append(b);
  }
  const container = el("div", "grid span-12");
  root.append(container);
  function update(c) {
    if (!c) return;
    current = c;
    [...bar.children].forEach((b) =>
      b.setAttribute("aria-selected", String(b.dataset.tab === active)),
    );
    const ros = c.data.ros || {},
      type = active === "hw" ? "hw" : ros.available ? active : "disabled";
    if (key !== type) {
      bag.forEach((x) => x.dispose());
      bag = [];
      key = type;
      container.replaceChildren();
      if (type === "disabled") {
        const box = panel(container, "ROS 2 观察器状态", 12),
          info = kv(box);
        note(
          box,
          "在已加载 ROS 2 Humble 环境的设备终端运行观察器，再将同一快照路径传给 Agent。",
        );
        code(box, monitoringCommand);
        code(
          box,
          'robotscope/scripts/run agent --device rk3576 --ros-file "${XDG_RUNTIME_DIR:-/tmp}/robotscope-$(id -u)/ros.json"',
        );
        render = (v) => {
          const r = v.data.ros || {},
            good = v.rows.filter((x) => x.data?.ros?.available).at(-1);
          info([
            [
              "观察器",
              r.reason === "adapter disabled" ? "未启用" : reasonText(r.reason),
            ],
            ["原始原因", r.reason],
            ["已载最近有效样本", ts(good?.received_ms)],
            ["配置入口", "robotscope/config/agent.json · ros_file"],
          ]);
        };
      } else
        render = {
          graph: topology,
          sensor: sensors,
          vision,
          nav: navigation,
          tf: qos,
          hw: hardware,
        }[type](container, bag, actions);
    }
    render(c);
  }
  return { update, dispose: () => bag.forEach((x) => x.dispose()) };
}
