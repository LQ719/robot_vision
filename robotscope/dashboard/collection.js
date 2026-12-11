import { S } from "./core/store.js";
import { api } from "./core/api.js";
import {
  fmt,
  mib,
  clock,
  ts,
  valid,
  percent,
  reasonText,
} from "./core/metrics.js";
import {
  el,
  set,
  button,
  select,
  field,
  panel,
  kv,
  note,
  code,
  badge,
} from "./components/ui.js";
import { table } from "./components/tables.js";
import { plane } from "./components/charts.js";

export function collection(root) {
  let d = {},
    pick = null,
    ctl = null,
    disposed = false,
    mode = "navigation",
    busy = false,
    selection = "",
    detailUpdate = null,
    plots = [];
  const head = panel(root, "传感器录制", 7),
    feedback = note(head, "正在查询本机录制器…"),
    group = el("div", "actions"),
    choose = select(
      "录制模式",
      ["monitor", "navigation", "full", "diagnostic"].map((k) => [k, k]),
      (v) => {
        mode = v;
        draw();
      },
    ),
    start = button("开始录制", () => change("start"), "primary"),
    stop = button("停止录制", () => change("stop")),
    notice = el("p", "note");
  choose.value = mode;
  group.append(field("录制模式", choose), start, stop);
  head.append(group, notice);
  const profile = kv(panel(root, "采集配置", 5));
  const sessions = table(
    panel(root, "采集会话", 12),
    ["机器人", "Session", "环境", "模式", "数据来源", "状态"],
    {
      search: "搜索采集会话",
      key: (r) => r[0] + "/" + r[1].text,
      empty: "该采集根目录尚无已登记会话",
    },
  );
  const detail = el("div", "grid span-12");
  root.append(detail);
  const disposePlots = () => {
    plots.forEach((p) => p.dispose());
    plots = [];
  };
  async function load() {
    ctl?.abort();
    ctl = new AbortController();
    const signal = ctl.signal;
    try {
      const data = await api(
        "collection",
        pick || { telemetry_session: S.session || "-" },
        signal,
      );
      if (disposed || signal.aborted) return;
      d = data;
      S.collection = d;
      draw();
    } catch (e) {
      if (!signal.aborted)
        set(feedback, reasonText(e.message) + " · " + e.message);
    }
  }
  async function change(action, extra = {}) {
    if (busy) return;
    busy = true;
    draw();
    set(notice, "正在提交请求…");
    try {
      const res = await fetch("/api/collection", {
        method: "POST",
        headers: {
          "Content-Type": "application/json",
          "X-RobotScope-Token": d.token,
        },
        body: JSON.stringify({ action, mode, ...extra }),
      });
      const r = await res.json();
      if (!res.ok) throw Error(r.error || res.statusText);
      set(
        notice,
        "服务已接受请求 · " +
          action +
          " " +
          (r.session || r.replay?.session || ""),
      );
      if (action === "start") pick = { session: r.session };
    } catch (e) {
      set(notice, "请求失败 · " + e.message);
    } finally {
      busy = false;
      if (!disposed) await load();
    }
  }
  function build(sel) {
    const m = sel.manifest,
      info = kv(panel(detail, "录制概况", 6)),
      quality = kv(panel(detail, "完整性与补传", 6));
    const topics = table(
      panel(detail, "话题与接收质量", 12),
      [
        "话题",
        "角色",
        "发现状态",
        "接收",
        "写入",
        "平均 Hz",
        "队列丢弃",
        "空间丢弃",
        "DDS 报告丢失",
      ],
      { search: "搜索录制话题", limit: 8 },
    );
    const episodes = table(
      panel(detail, "Episode 与任务结果", 6),
      ["任务", "结果", "原因", "有效 / 总步数"],
      { limit: 5 },
    );
    const datasetBox = panel(detail, "训练数据集", 6),
      dataset = kv(datasetBox);
    if (sel.dataset_command) code(datasetBox, sel.dataset_command);
    const preview = sel.preview;
    if (preview?.laser?.length) {
      const radar = plane(
          panel(detail, "决策雷达", 6, "有限回波 · 单位 m"),
          true,
        ),
        trajectory = plane(panel(detail, "轨迹", 6, "决策预览 · 平面坐标 m"));
      plots.push(radar, trajectory);
      const pts = [],
        radius = preview.ranges_m;
      preview.laser.forEach((r, i) => {
        if (preview.mask?.[i] === 2 && valid(r) && valid(radius)) {
          const a = Math.PI * ((i * 2) / preview.laser.length - 1);
          pts.push([r * radius * Math.cos(a), r * radius * Math.sin(a)]);
        }
      });
      radar(pts, radius);
      trajectory(preview.trajectory || []);
    } else
      note(panel(detail, "数据预览", 12), "尚无导出生成的决策雷达或轨迹预览。");
    const faults = table(
      panel(detail, "录制故障窗口", 6),
      ["接收时间", "原因", "前 / 后秒数"],
      { limit: 5 },
    );
    const replay = panel(detail, "隔离传感器回放", 6),
      replayInfo = kv(replay);
    if (sel.replay_command && m.state === "stopped")
      code(replay, sel.replay_command);
    const controls = el("div", "actions");
    replay.append(controls);
    const kind = select(
        "回放输入",
        [
          ["navigation", "导航传感器"],
          ["vision", "视觉输入"],
        ],
        () => {},
      ),
      fault = select(
        "故障位置",
        [["", "从头播放"], ...(sel.faults || []).map((f) => [f.id, f.reason])],
        () => {},
      ),
      domain = el("input"),
      speed = el("input");
    domain.type = speed.type = "number";
    domain.min = "1";
    domain.max = "232";
    domain.value = m.dds_domain === 97 ? "98" : "97";
    speed.min = ".1";
    speed.max = 16;
    speed.step = ".1";
    speed.value = 1;
    controls.append(
      field("输入", kind),
      field("独立 DDS 域", domain),
      field("倍率", speed),
      field("故障跳转", fault),
    );
    const buttons = [];
    for (const [action, label] of [
      ["play", "载入并暂停"],
      ["pause", "暂停"],
      ["resume", "播放"],
      ["rate", "应用倍率"],
      ["end-playback", "停止回放"],
    ]) {
      const b = button(label, () =>
        change(action, {
          kind: kind.value,
          domain: +domain.value,
          rate: +speed.value,
          fault: fault.value,
          robot: m.robot,
          session: m.session,
        }),
      );
      controls.append(b);
      buttons.push([b, action]);
    }
    return (s) => {
      const rec = s.recording || {},
        m = s.manifest,
        integ = s.integrity || {},
        back = s.board_spool || {},
        ds = s.dataset || {},
        p = s.profile || {};
      info([
        ["机器人 / 采集 Session", m.robot + " / " + m.session],
        [
          "遥测会话关联",
          m.telemetry?.session ||
            (m.session === S.session ? "会话编号一致" : "独立选择的采集归档"),
        ],
        ["环境 / 模式", m.environment + " / " + m.mode],
        ["状态 / 原因", m.state + " · " + (rec.reason ?? m.reason ?? "—")],
        ["录制时长", fmt(rec.elapsed_s) + " 秒"],
        [
          "文件大小 / 队列峰值",
          mib(rec.bytes) +
            " MiB / " +
            fmt(
              valid(rec.queue_peak_bytes) ? rec.queue_peak_bytes / 1024 : null,
            ) +
            " KiB",
        ],
        ["最近更新", ts(valid(rec.updated_ns) ? rec.updated_ns / 1e6 : null)],
      ]);
      quality([
        [
          "录制文件校验",
          integ.ok == null
            ? "尚未校验"
            : integ.ok
              ? "已通过"
              : "失败 · " + (integ.errors || []).join(", "),
        ],
        [
          "缺失角色",
          integ.missing_roles?.join(", ") ||
            (integ.missing_roles ? "无" : "尚未核查"),
        ],
        [
          "时钟段 / 近期时钟异常",
          fmt(rec.clock_epoch, 0) +
            " / " +
            (rec.events
              ?.filter((e) => e.kind?.includes("clock"))
              .map((e) => e.kind)
              .join(", ") || (rec.events ? "未记录" : "未知")),
        ],
        ["补传链路", back.connection],
        [
          "待传 / 已确认 / 重试",
          [back.pending, back.acked, back.retries]
            .map((n) => fmt(n, 0))
            .join(" / "),
        ],
        [
          "电脑已收补传",
          s.backfill
            ? Object.values(s.backfill).reduce((a, b) => a + b, 0)
            : "未采集",
        ],
      ]);
      const expect = Object.fromEntries(
        Object.entries(p.topics || {}).map(([role, v]) => [v.name, role]),
      );
      const stream = rec.streams || {},
        graph = rec.graph || {};
      topics(
        [
          ...new Set([
            ...Object.keys(expect),
            ...Object.keys(stream),
            ...Object.keys(graph),
          ]),
        ].map((k) => {
          const v = stream[k] || {},
            g = graph[k] || {};
          return [
            k,
            expect[k] || v.role,
            g.state === "undiscovered"
              ? "未发现"
              : g.state === "unavailable"
                ? reasonText(g.reason) + " · " + g.reason
                : g.state || "未记录",
            v.received,
            v.written,
            fmt(
              v.last_rx_ns > v.first_rx_ns
                ? ((v.received - 1) * 1e9) / (v.last_rx_ns - v.first_rx_ns)
                : null,
            ),
            v.dropped,
            v.budget_dropped,
            v.dds_reported_lost,
          ];
        }),
      );
      episodes(
        (s.episodes || []).map((e) => [
          e.episode,
          e.outcome,
          e.reason,
          fmt(e.valid, 0) + " / " + fmt(e.rows, 0),
        ]),
      );
      dataset([
        ["有效样本 / 总决策", fmt(ds.valid, 0) + " / " + fmt(ds.rows, 0)],
        [
          "无效样本 / 有效率",
          fmt(
            valid(ds.valid) && valid(ds.rows) ? ds.rows - ds.valid : null,
            0,
          ) +
            " / " +
            fmt(percent(ds.valid, ds.rows)) +
            "%",
        ],
        [
          "雷达 / 其余状态 / 动作维度",
          ds.inputs != null
            ? [ds.laser_bins, ds.inputs - ds.laser_bins, ds.outputs].join(" / ")
            : p.laser?.bins === 360
              ? "360 / 4 / 2（配置契约）"
              : "未记录",
        ],
        ["NPZ 形状校验", ds.shape_checked ? "导出时已核验" : "无形状校验记录"],
        ["导出方法 / 路径", ds.path ? ds.method + " · " + ds.path : "尚未导出"],
      ]);
      faults(
        (s.faults || []).map((f) => [
          ts(f.at_rx_ns / 1e6),
          f.reason,
          fmt(f.observed_pre_s) + " / " + fmt(f.observed_post_s),
        ]),
      );
      const v = d.replay || {},
        same = v.session === m.session && v.robot === m.robot;
      replayInfo([
        [
          "本地回放控制",
          d.replay_enabled ? "已启用" : "未启用 · run history --enable-replay",
        ],
        [
          "播放器",
          d.playing
            ? v.paused
              ? "已载入并暂停"
              : "播放中"
            : d.replay_exit > 0
              ? "启动或回放失败 · 退出码 " + d.replay_exit
              : "已停止",
        ],
        [
          "目标 / 输入",
          [v.session, v.kind].filter(Boolean).join(" / ") || "未载入",
        ],
        [
          "隔离域 / 倍率 / 故障位置",
          [v.domain, v.rate, v.fault || "起点"]
            .map((v) => v ?? "—")
            .join(" / "),
        ],
      ]);
      controls.hidden = !d.replay_enabled || m.state !== "stopped";
      buttons.forEach(([b, a]) => {
        b.disabled = busy || (a === "play" ? d.playing : !d.playing || !same);
      });
    };
  }
  function draw() {
    set(
      feedback,
      d.enabled
        ? d.owned_running
          ? "录制进程运行中 · " + d.owned_session
          : d.last_exit != null && d.last_exit !== 0
            ? "录制失败 · 退出码 " + d.last_exit
            : "本机录制控制已启用"
        : "录制控制未启用 · 使用 run local --enable-recording 可启用本机控制。",
    );
    start.disabled = !d.enabled || d.owned_running || busy;
    stop.disabled = !d.enabled || !d.owned_running || busy;
    const kinds = d.profiles?.[mode] || [];
    profile([
      ["环境 / 模式", (d.environment || "—") + " / " + mode],
      ["配置的采集角色", kinds.join(", ") || "等待配置"],
      ["配置入口", "robotscope/config/collection.json"],
      [
        "RK3576 同板隔离测试",
        d.fixture_costs?.[mode]
          ? "机器人端 " +
            fmt(d.fixture_costs[mode].robot_collection_cpu_one_core_pct, 2) +
            "% · 电脑端 " +
            fmt(d.fixture_costs[mode].pc_collection_cpu_one_core_pct, 2) +
            "%（单核，" +
            d.fixture_costs[mode].repetitions +
            " 轮均值）"
          : "该模式尚无同口径对照记录",
      ],
      [
        "本次录制开销",
        d.selected?.recording
          ? mib(d.selected.recording.bytes) +
            " MiB · 队列峰值 " +
            mib(d.selected.recording.queue_peak_bytes) +
            " MiB"
          : "未选择录制记录",
      ],
    ]);
    sessions(
      (d.sessions || []).map((s) => [
        s.robot,
        {
          text: s.session,
          action: () => {
            pick = { robot: s.robot, session: s.session };
            load();
          },
        },
        s.environment,
        s.mode,
        s.labels === "isolated_fixture" ? "隔离测试" : s.labels || "录制会话",
        s.state,
      ]),
    );
    const sel = d.selected,
      k = sel
        ? [
            sel.manifest.robot,
            sel.manifest.session,
            Boolean(sel.preview),
            Boolean(sel.replay_command),
          ].join("/")
        : "empty";
    if (k !== selection) {
      selection = k;
      disposePlots();
      detail.replaceChildren();
      detailUpdate = sel ? build(sel) : null;
      if (!sel) {
        const box = panel(detail, "采集质量与训练数据", 12);
        note(
          box,
          d.matching_sessions > 1
            ? "此遥测会话关联了多个录制，请在上表选择机器人和采集 Session。"
            : "此遥测会话没有关联的传感器录制。可从采集会话表选择独立归档，查看话题质量、Episode、数据集及隔离回放。",
        );
      }
    }
    if (sel) detailUpdate(sel);
  }
  document.addEventListener("rs-collection-refresh", load);
  load();
  return {
    update() {},
    dispose() {
      disposed = true;
      ctl?.abort();
      disposePlots();
      document.removeEventListener("rs-collection-refresh", load);
    },
  };
}
