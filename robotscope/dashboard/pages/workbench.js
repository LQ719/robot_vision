import { latency } from "./latency.js";
import { api } from "../core/api.js";
import { S } from "../core/store.js";
import { ts, fmt, gib, mib, valid } from "../core/metrics.js";
import { el, panel, kv, set, button, note } from "../components/ui.js";
import { table } from "../components/tables.js";
import { interpret } from "../core/interpret.js";
import { distributionPanel } from "../components/distribution.js";
import { guide } from "../components/business.js";
import { missionView, overviewBusiness, asset } from "./missions.js";
import { experiments } from "./experiments.js";
import { overview } from "./overview.js";

export const groups = [
  [
    "实时观测",
    [
      ["overview", "运行总览"],
      ["hardware", "系统资源"],
      ["network", "ROS 2 与通信"],
    ],
  ],
  [
    "性能分析",
    [
      ["latency", "全链路时延分析"],
      ["experiments", "实验与性能对比"],
    ],
  ],
  [
    "机器人业务",
    [
      ["exploration", "导航与控制"],
      ["vision", "视觉与感知"],
    ],
  ],
  ["故障诊断", [["incidents", "故障分析工作台"]]],
  [
    "数据与管理",
    [
      ["history", "会话与数据管理"],
      ["settings", "设备与配置"],
    ],
  ],
];
// Keep the V2 hashes bookmarkable. Only the selected child mounts its charts.
export const sections = {
  hardware: [
    ["hardware", "系统与硬件"],
    ["process", "进程与线程"],
  ],
  network: [
    ["network", "网络通信"],
    ["robot", "ROS 2 与机器人"],
  ],
  exploration: [
    ["exploration", "自主探索"],
    ["map", "地图与定位"],
    ["plans", "路径规划"],
    ["patrol", "导航与巡检"],
  ],
  experiments: [
    ["experiments", "实验对比"],
    ["performance", "性能归档"],
    ["training", "模型训练与评估"],
  ],
  history: [
    ["history", "历史运行"],
    ["collection", "数据采集"],
    ["reports", "归档与导出"],
  ],
  incidents: [
    ["incidents", "故障与诊断"],
    ["events", "事件时间线"],
  ],
};
export function parentOf(tab) {
  return (
    Object.keys(sections).find((k) => sections[k].some(([id]) => id === tab)) ||
    tab
  );
}
function preview(root) {
  const p = panel(root, "实时相机预览", 12, "独立 JPEG 通道 · 仅在打开时请求"),
    img = el("img", "preview-frame"),
    status = note(p, "");
  const b = button("打开检测图", () => start("annotated")),
    raw = button("打开原始相机图", () => start("raw")),
    stopBtn = button("停止预览", stop);
  p.firstChild.append(b, raw, stopBtn);
  p.append(img);
  img.hidden = true;
  let timer = 0,
    ctrl,
    src,
    kind;
  function stop() {
    kind = null;
    clearTimeout(timer);
    ctrl?.abort();
    if (src) URL.revokeObjectURL(src);
    src = null;
    img.removeAttribute("src");
    img.hidden = true;
    stopBtn.hidden = true;
  }
  async function read() {
    if (!kind || document.hidden) {
      stop();
      return;
    }
    ctrl = new AbortController();
    const signal = ctrl.signal;
    try {
      const transferStart = performance.now();
      const res = await fetch(
        asset("preview", {
          kind,
          session: S.session,
          instance: S.instance,
          device: S.device,
        }),
        { signal, cache: "no-store" },
      );
      if (res.status === 204) {
        if (src) URL.revokeObjectURL(src);
        src = null;
        img.removeAttribute("src");
        img.hidden = true;
        set(status, "等待本实例的新帧，请检查独立预览观察器和图像话题。");
      } else if (res.ok) {
        const meta = JSON.parse(
            decodeURIComponent(res.headers.get("X-Frame-Info")),
          ),
          blob = await res.blob();
        if (!kind || signal.aborted) return;
        const next = URL.createObjectURL(blob);
        img.src = next;
        if (src) URL.revokeObjectURL(src);
        src = next;
        img.hidden = false;
        set(
          status,
          meta.topic +
            " · " +
            meta.width +
            "×" +
            meta.height +
            " · " +
            meta.frame +
            " · 曝光 " +
            meta.stamp_ns +
            " ns · HTTP 接收到完整 JPEG " +
            fmt(performance.now() - transferStart) +
            " ms · JPEG " +
            fmt(blob.size / 1024) +
            " KiB",
        );
      } else throw Error((await res.json()).error || res.statusText);
    } catch (e) {
      if (!signal.aborted) set(status, e.message);
    }
    if (kind && !signal.aborted) timer = setTimeout(read, 1000);
  }
  function start(k) {
    stop();
    kind = k;
    stopBtn.hidden = false;
    read();
  }
  const visibility = () => {
    if (document.hidden) stop();
  };
  document.addEventListener("visibilitychange", visibility);
  stop();
  return {
    update(c) {
      const enabled =
        c.live && !S.paused && S.status.settings?.preview_enabled && S.device;
      p.hidden = !c.live;
      b.disabled = raw.disabled = !enabled;
      if (!enabled) {
        stop();
        set(
          status,
          c.live
            ? "采集端与 Server 需显式配置 preview-root 并启动 run preview。"
            : "历史模式可从所选任务查看已保存的同帧证据图。",
        );
      } else if (!kind) set(status, "选择原始相机或检测图以启用低频订阅");
    },
    dispose() {
      stop();
      document.removeEventListener("visibilitychange", visibility);
    },
  };
}
function hardware(root, actions) {
  const p = panel(root, "资源竞争与业务进程", 7),
    tableRows = table(
      p,
      ["受监控进程", "CPU 单核 %", "RSS MiB", "线程", "启动标识"],
      { limit: 5 },
    );
  const q = panel(root, "内存与加速器", 5),
    stats = kv(q);
  const core = panel(root, "各核运行条件", 12),
    cpu = table(core, ["核心", "负载 %", "频率 MHz", "调频策略", "在线观测"], {
      limit: 10,
    });
  const rest = el("details", "advanced span-12");
  rest.append(el("summary", "", "系统趋势、磁盘与温区明细"));
  const more = el("div", "grid");
  rest.append(more);
  root.append(rest);
  let old, latest;
  rest.ontoggle = () => {
    if (rest.open && latest) (old ??= overview(more, actions)).update(latest);
  };
  return {
    update(c) {
      const d = c.data,
        s = d.system || {},
        h = d.hardware || {};
      tableRows(
        [...(d.processes || [])]
          .sort((a, b) => (b.cpu_pct ?? -1) - (a.cpu_pct ?? -1))
          .map((v) => [
            {
              text: v.name || String(v.pid),
              action: () => actions.navigate("process"),
            },
            fmt(v.cpu_pct),
            mib(v.rss),
            v.threads,
            v.start_ticks,
          ]),
      );
      stats([
        [
          "系统内存可用 / 总量",
          gib(s.mem_available) + " / " + gib(s.mem_total) + " GiB",
        ],
        ["缓存 / 缓冲", mib(s.cached) + " / " + mib(s.buffers) + " MiB"],
        [
          "NPU / GPU",
          fmt(h.npu?.load_pct) + " / " + fmt(h.gpu?.load_pct) + "%",
        ],
        ["采样开销", fmt(d.agent?.collect_ms) + " ms"],
        [
          "CPU / 内存 / I/O 压力（10 秒）",
          ["cpu", "memory", "io"]
            .map((k) =>
              valid(s.pressure?.[k]?.some_avg10_pct)
                ? fmt(s.pressure[k].some_avg10_pct) + "%"
                : "未提供",
            )
            .join(" / "),
        ],
        [
          "热节流计数",
          (s.cores || []).some((x) => valid(x.throttle_count))
            ? (s.cores || []).map((x) => fmt(x.throttle_count, 0)).join(" / ")
            : "驱动未提供",
        ],
      ]);
      cpu(
        (s.cores || []).map((v) => [
          v.name,
          fmt(v.pct),
          fmt(valid(v.khz) ? v.khz / 1000 : null),
          v.governor || "未记录",
          v.online === true ? "本次在线" : "归档未标记",
        ]),
      );
      latest = c;
      if (rest.open) (old ??= overview(more, actions)).update(c);
    },
    dispose: () => old?.dispose(),
  };
}
function settings(root) {
  const scope = kv(panel(root, "设备与实例", 6)),
    svc = kv(panel(root, "观测服务与存储", 6)),
    config = kv(panel(root, "采集与告警配置", 12));
  return {
    update(c) {
      const m =
          S.devices.find(
            (v) => v.device === S.device && v.instance === S.instance,
          )?.metadata || {},
        v = S.status.settings || {};
      scope([
        ["设备", S.device],
        ["Agent 实例", S.instance],
        ["遥测会话", S.session],
        ["版本 / Git", [m.version, m.git].filter(Boolean).join(" / ")],
        ["操作系统 / 内核", [m.os, m.kernel].filter(Boolean).join(" / ")],
      ]);
      svc([
        ["当前服务版本", S.status.version],
        [
          "数据库 / 当前服务状态",
          S.status.db + " · " + (S.status.storage?.state || "只读"),
        ],
        [
          "任务 / 录制根目录",
          (v.mission_root || "未公开") +
            " · " +
            (v.collection_root || "未公开"),
        ],
        [
          "当前服务录制 / 回放权限",
          (S.status.recording?.enabled ? "开启" : "关闭") +
            " / " +
            (v.enable_replay ? "开启" : "关闭"),
        ],
        ["预览服务配置", v.preview_enabled ? "开启" : "关闭"],
        ["当前服务窗口 前 / 后", fmt(v.pre_s) + " / " + fmt(v.post_s) + " s"],
        ["当前服务数据库配额", fmt(v.max_mib) + " MiB"],
      ]);
      config([
        ["采样周期", fmt(c.data.agent?.interval_ms ?? m.interval_ms) + " ms"],
        [
          "资源保护",
          [c.data.agent?.level, c.data.agent?.pressure]
            .filter(Boolean)
            .join(" · ") || "未报告",
        ],
        [
          "观察器订阅数 / 图扫描 ms",
          fmt(c.data.ros?.subscription_count) +
            " / " +
            fmt(c.data.ros?.graph?.scan_ms),
        ],
        [
          "Trace 帧 / 批次",
          fmt(c.data.agent?.trace_frames) +
            " / " +
            fmt(c.data.agent?.trace_batches),
        ],
        ["板端告警队列丢弃", fmt(c.data.agent?.alert_dropped)],
        ["匹配进程名", (m.names || []).join(", ") || "未记录名称"],
        ["显式 PID", (m.pids || []).join(", ") || "无已记录 PID"],
        [
          "常驻进程策略",
          JSON.stringify({
            names: m.parameters?.critical_names ?? [],
            pids: m.parameters?.critical_pids ?? [],
          }),
        ],
        ["遥测协议版本", m.wire_version],
        [
          "观察器业务告警配置",
          Array.isArray(c.data.ros?.rules)
            ? c.data.ros.rules
                .map(
                  (r) =>
                    r.topic +
                    " · " +
                    r.name +
                    " · " +
                    r.metric +
                    " " +
                    r.direction +
                    " " +
                    r.trigger +
                    " / " +
                    r.hold_s +
                    " s，恢复 " +
                    r.clear +
                    " / " +
                    r.clear_s +
                    " s",
                )
                .join("；") || "本快照未启用业务数值规则"
            : "采样未记录",
        ],
        [
          "观察器 / DDS 域",
          (c.data.ros?.available ? "快照可用" : "未取得快照") +
            " / " +
            (c.data.ros?.domain ?? "—"),
        ],
        [
          "采样内阈值",
          m.parameters
            ? Object.entries(m.parameters)
                .filter(([k]) => /warn|seconds|growth|temp|threshold/.test(k))
                .map(([k, v]) => k + "=" + v)
                .join(" · ") || "未登记阈值"
            : "旧样本缺少配置",
        ],
      ]);
    },
  };
}
export function install(pages) {
  pages.latency = latency;
  pages.hardware = hardware;
  pages.settings = settings;
  for (const k of [
    "patrol",
    "experiments",
    "training",
    "performance",
    "reports",
  ])
    pages[k] = (r, a) => experiments(r, a, k);
  for (const k of ["map", "exploration", "plans", "vision"])
    pages[k] = (r, a) => {
      let live = null,
        archive;
      if (k === "vision") {
        live = preview(r);
        const buttonRow = el("div", "actions span-12");
        buttonRow.append(button("查看全链路时延", () => a.navigate("latency")));
        r.append(buttonRow);
      }
      if (k !== "vision") {
        const t = panel(r, "当前遥测位姿与路径", 12, "仅叠加相同坐标系的观测");
        const details = el("details");
        details.append(el("summary", "", "展开遥测空间视图"));
        t.append(details);
        const host = el("div", "grid");
        details.append(host);
        let scene = null,
          latest;
        function unmount() {
          scene?.dispose();
          scene = null;
          host.replaceChildren();
        }
        details.ontoggle = () => {
          if (!details.open) {
            unmount();
            return;
          }
          if (!scene) scene = overviewBusiness(host, a);
          if (latest) scene.update(latest);
        };
        live = {
          update(c) {
            latest = c;
            scene?.update(c);
          },
          dispose() {
            details.ontoggle = null;
            unmount();
          },
        };
      }
      archive = missionView(r, a, k);
      return {
        update(c) {
          live?.update(c);
          archive.update(c);
        },
        dispose() {
          live?.dispose();
          archive.dispose();
        },
      };
    };
}
export function decorate(root, actions, page, view) {
  if (page === "latency") return view;
  const first = {
    overview: "task",
    network: "peer",
    process: "resource",
    hardware: "resource",
    robot: "qos",
    vision: "output",
    plans: "task",
    map: "imu",
    collection: "backlog",
    incidents: "resource",
    history: "response",
    training: "inference",
    events: "peer",
    settings: "qos",
  };
  let current,
    overviewExtra,
    insight = null,
    previous = null;
  const questions = {
    overview: [
      ["机器人正在做什么", "task"],
      ["感知是否更新", "vision"],
    ],
    hardware: [
      ["哪个匹配进程占用单核最多", "cpu"],
      ["内存是否在增长", "memory"],
      ["NPU 是否伴随推理变慢", "accelerator"],
    ],
    process: [
      ["当前匹配进程的主要负载", "cpu"],
      ["同启动实例的 RSS 变化", "memory"],
    ],
    robot: [
      ["业务话题更新情况", "links"],
      ["当前任务进展", "task"],
    ],
    vision: [
      ["当前视觉输出", "vision"],
      ["同源阶段耗时变化", "compare"],
      ["推理队列", "queue"],
    ],
    incidents: [
      ["光标处的资源证据", "cpu"],
      ["光标处的通信证据", "links"],
    ],
  };
  if (questions[page]) {
    const p = panel(root, "当前观测能说明什么", 12);
    const archivePhoto =
      page === "vision" && S.mode === "history"
        ? root.querySelector(".evidence-image")?.closest(".panel")
        : null;
    if (archivePhoto?.nextElementSibling)
      archivePhoto.nextElementSibling.after(p);
    else root.prepend(p);
    insight = kv(p);
  }
  if (page === "overview") {
    const b = el("div", "grid span-12");
    root.prepend(b);
    overviewExtra = overviewBusiness(b, actions);
  }
  const closeDistribution = page === "history" ? distributionPanel(root) : null;
  const diagnostic = guide(
    root,
    () => current,
    actions,
    first[page] || "task",
    page,
  );
  return {
    update(c) {
      current = c;
      const qualityKey =
        String(c.last?.id) +
        c.stale +
        JSON.stringify(
          Object.entries(c.data.ros?.rates || {}).map(([topic, r]) => [topic, r.timeout]),
        ) +
        c.data.hardware?.npu?.quality;
      if (insight && previous !== qualityKey) {
        previous = qualityKey;
        const data = interpret(c);
        insight(questions[page].map(([k, v]) => [k, data[v]]));
      }
      view?.update?.(c);
      overviewExtra?.update(c, qualityKey);
      diagnostic();
    },
    dispose() {
      view?.dispose?.();
      overviewExtra?.dispose();
      closeDistribution?.();
    },
  };
}
// 完成快照的系统时钟随目录名一同复制。拷贝旧任务时文件修改时间可能更晚。
function latestMission(rows) {
  let latest,
    timestamp = "";
  for (const row of rows) {
    if (row.fixture) continue;
    const match = /^(?:completed|failure)-([0-9]{19})-[0-9]+$/.exec(row.id);
    if (match && match[1] > timestamp) {
      timestamp = match[1];
      latest = row;
    }
  }
  return latest || rows.find((row) => !row.fixture);
}

export async function setupMissions(refresh, problem) {
  const field = document.getElementById("mission-field"),
    sel = document.getElementById("mission"),
    follow = "@latest";
  let rows = [],
    options = "",
    pending = false;
  field.hidden = false;
  sel.replaceChildren(
    new Option("独立任务归档…", ""),
    new Option("自动跟随最新任务", follow),
  );
  function select() {
    const row =
      sel.value === follow
        ? latestMission(rows)
        : rows.find((r) => r.id === sel.value);
    const id = row?.id || "",
      revision = row?.revision ?? row?.modified_ms ?? "";
    if (id !== S.mission || revision !== S.missionRevision ||
        S.followMission !== (sel.value === follow)) {
      S.mission = id;
      S.missionRevision = revision;
      S.followMission = sel.value === follow;
      refresh();
    }
    sel.title = S.followMission ? "自动跟随最新任务 · " + (id || "等待归档") : id;
  }
  sel.onchange = select;
  const live = () => S.mode === "live" && !S.paused && !document.hidden;
  async function poll(initial = false) {
    if (pending || (!initial && !live())) return;
    pending = true;
    try {
      const result = await api("missions");
      if (!initial && !live()) return;
      rows = result.filter((r) => !r.id.endsWith(".partial"));
      const selected = sel.value;
      const choices = rows.map((r) => [
        r.id,
        (r.fixture ? "测试夹具 · " : "") + r.id,
      ]);
      if (
        selected && selected !== follow && !rows.some((r) => r.id === selected)
      )
        choices.unshift([selected, selected + " · 已移除"]);
      const signature = JSON.stringify(choices);
      if (options !== signature) {
        options = signature;
        sel.replaceChildren(
          sel.options[0],
          sel.options[1],
          ...choices.map(([value, text]) => new Option(text, value)),
        );
        sel.value = selected;
      }
      select();
      problem(null);
    } catch (e) {
      problem("任务归档刷新失败 · " + e.message);
    } finally {
      pending = false;
    }
  }
  await poll(true);
  return {
    poll,
    open() {
      if (!sel.value) {
        sel.value = S.mode === "live" ? follow : latestMission(rows)?.id || "";
        select();
      }
      poll();
    },
  };
}
