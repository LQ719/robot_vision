import { api, experimentCatalog } from "../core/api.js";
import { S } from "../core/store.js";
import { fmt, ts, valid } from "../core/metrics.js";
import {
  el,
  panel,
  kv,
  note,
  button,
  select,
  field,
  set,
  raw,
  metricHelp,
} from "../components/ui.js";
import { table } from "../components/tables.js";
import { asset, download, saveJson } from "./missions.js";

export function chart(parent, series, unit, bars = false) {
  const canvas = el("canvas", "exp-chart");
  canvas.width = 960;
  canvas.height = 230;
  canvas.setAttribute("aria-label", unit + " · 归档数据趋势");
  parent.append(canvas);
  const g = canvas.getContext("2d"),
    nums = series.flatMap((s) => s.data).filter(valid);
  if (!nums.length) {
    canvas.remove();
    note(parent, "没有有效指标");
    return;
  }
  let lo = bars ? 0 : Math.min(...nums),
    hi = Math.max(...nums);
  if (hi === lo) {
    hi += 1;
    lo -= 1;
  }
  const x = (i, n) => (n === 1 ? 495 : 55 + (880 * i) / Math.max(1, n - 1)),
    y = (v) => 191 - (160 * (v - lo)) / (hi - lo),
    colors = ["#5acaba", "#82a8ff", "#f4ba67", "#c68adc"];
  g.font = "14px sans-serif";
  g.lineWidth = 1;
  for (let i = 0; i < 4; i++) {
    const v = lo + ((hi - lo) * i) / 3;
    g.strokeStyle = "#344555";
    g.beginPath();
    g.moveTo(52, y(v));
    g.lineTo(937, y(v));
    g.stroke();
    g.fillStyle = "#bdcada";
    g.fillText(fmt(v, 2), 3, y(v) + 4);
  }
  for (const [j, s] of series.entries()) {
    g.fillStyle = g.strokeStyle = colors[j % 4];
    if (bars) {
      const step = 880 / s.data.length;
      s.data.forEach((n, i) => {
        if (valid(n)) g.fillRect(55 + i * step, y(n), step - 2, y(0) - y(n));
      });
      continue;
    }
    g.lineWidth = 3;
    g.beginPath();
    let prev = false;
    s.data.forEach((v, i) => {
      if (!valid(v)) {
        prev = false;
        return;
      }
      if (prev) g.lineTo(x(i, s.data.length), y(v));
      else g.moveTo(x(i, s.data.length), y(v));
      prev = true;
    });
    g.stroke();
    s.data.forEach((v, i) => {
      if (
        valid(v) &&
        (s.data.length <= 18 ||
          (!valid(s.data[i - 1]) && !valid(s.data[i + 1])))
      ) {
        g.beginPath();
        g.arc(x(i, s.data.length), y(v), 3.5, 0, 2 * Math.PI);
        g.fill();
      }
    });
  }
  const legend = el("div", "chartkeys");
  series.forEach((s, i) => {
    const t = el("span", "", s.name);
    t.style.color = colors[i % 4];
    legend.append(t);
  });
  parent.append(legend);
  g.fillStyle = "#bdcada";
  g.fillText(unit, 55, 220);
}
export function experiments(root, actions, tab) {
  let controls = new AbortController(),
    disposed = false,
    lastMission = S.mission;
  const cleanupLab = tab === "experiments" ? lab(root) : null;
  const status = note(root, "正在读取实验产物目录");
  status.classList.add("span-12");
  const body = el("div", "grid span-12");
  root.append(body);
  const project = (id, file, sig) => api("experiment", { id, file }, sig);
  function publish(parent, label, doc) {
    parent.append(
      button(label, () =>
        saveJson("robotscope-analysis.json", {
          product: "RobotScope 3.1",
          generated_utc: new Date().toISOString(),
          ...doc,
        }),
      ),
    );
  }
  async function load() {
    try {
      const sig = controls.signal;
      const catalog = await experimentCatalog();
      if (disposed) return;
      if (tab === "reports") {
        const p = panel(body, "报告目录", 12, "查看原件、来源与文件更新时间"),
          filter = select(
            "报告类型",
            [["", "全部类型"], ...catalog.map((r) => [r.id, r.label])],
            draw,
          );
        p.firstChild.append(filter);
        const rows = table(
          p,
          ["来源", "类型", "文件", "大小 KiB", "更新时间", "下载"],
          { search: "搜索文件或来源", limit: 12, key: (r) => r[2] },
        );
        function draw() {
          rows(
            catalog
              .filter((r) => !filter.value || r.id === filter.value)
              .flatMap((r) =>
                r.files.map((f) => [
                  r.label,
                  f.name.split(".").at(-1),
                  f.source,
                  fmt(f.bytes / 1024),
                  ts(f.modified_ms),
                  {
                    text: "下载原件",
                    action: () => {
                      location.href = asset("experiment-asset", {
                        id: r.id,
                        file: f.name,
                        download: 1,
                      });
                    },
                  },
                ]),
              ),
          );
        }
        draw();
        const m = panel(body, "任务与诊断报告", 12);
        m.append(
          button("生成所选任务报告", () => actions.navigate("exploration")),
          button("从故障窗口生成诊断报告", () => actions.navigate("incidents")),
        );
        if (S.mission) {
          const d = await api("mission", { id: S.mission }, sig);
          if (disposed) return;
          if (S.status.public_archive)
            note(m, "仅提供已审核的附件。其余任务文件与原始日志未公开。");
          for (const f of d?.files ?? [])
            download(
              m,
              f.name,
              asset("mission-asset", { id: d.id, kind: f.id, download: 1 }),
            );
        }
      } else if (tab === "training") {
        const [rows, test] = await Promise.all([
          project("training", "results.csv", sig),
          project("training", "test_metrics.json", sig),
        ]);
        if (disposed) return;
        const p = panel(
            body,
            "模型训练曲线",
            8,
            "Ultralytics results.csv · 实际 Epoch",
          ),
          q = panel(body, "独立测试集", 4);
        const plot = el("div");
        p.append(plot);
        const keys = Object.keys(rows[0] || {}).filter((k) =>
          /^(train\/|val\/|metrics\/|lr\/)/.test(k),
        );
        const sel = select(
          "训练指标",
          keys.map((k) => [k, k]),
          draw,
        );
        p.firstChild.append(sel);
        function draw() {
          plot.replaceChildren();
          if (rows.length === 1)
            note(
              plot,
              "仅记录 1 个 Epoch · " +
                sel.value +
                " = " +
                rows[0][sel.value] +
                "，收敛趋势仍未知。",
            );
          chart(
            plot,
            [
              {
                name: sel.value,
                data: rows.map((r) =>
                  r[sel.value] === "" ? null : Number(r[sel.value]),
                ),
              },
            ],
            "Epoch " +
              (rows[0]?.epoch || "—") +
              " – " +
              (rows.at(-1)?.epoch || "—"),
          );
        }
        draw();
        kv(q)([
          ["Epoch 数", rows.length],
          ["数据划分", test.split],
          ["mAP50", fmt(test.map50, 4)],
          ["mAP50–95", fmt(test.map50_95, 4)],
          ["权重", test.weights],
        ]);
        const classPanel = panel(
          body,
          "独立测试集逐类结果",
          12,
          "test_metrics.json · 同一测试划分",
        );
        table(classPanel, [
          "类别",
          "精确率 Precision",
          "召回率 Recall",
          "AP50",
          "AP50–95",
        ])(
          Object.entries(test.per_class || {}).map(([name, m]) => [
            name,
            fmt(m.precision, 4),
            fmt(m.recall, 4),
            fmt(m.ap50, 4),
            fmt(m.ap50_95, 4),
          ]),
        );
        for (const name of ["BoxPR_curve.png", "confusion_matrix.png"]) {
          const b = panel(body, name, 6);
          const im = el("img", "report-img");
          im.loading = "lazy";
          im.alt = name;
          im.src = asset("experiment-asset", { id: "training", file: name });
          b.append(im);
          download(
            b,
            "下载图片",
            asset("experiment-asset", {
              id: "training",
              file: name,
              download: 1,
            }),
          );
        }
      } else if (tab === "patrol") {
        const d = await project("patrol", "survey-summary.json", sig);
        if (disposed) return;
        const p = panel(body, "巡检区段与完成情况", 8);
        table(p, ["运行号", "停止原因", "仿真外墙钟 s", "距离 m", "确认静止"])(
          d.segments.map((s) => [
            s.run_id,
            s.reason,
            fmt(s.duration_wall_s),
            fmt(s.distance_m),
            s.stopped_verified ? "有反馈" : "未确认",
          ]),
        );
        const q = panel(body, "巡检汇总", 4);
        kv(q)([
          ["有效区段", d.segments.length],
          ["实测距离 m", d.distance_m],
          ["处理帧", d.frames],
          ["二维检测框", d.total_detections],
          ["有效 FPS", d.average_active_fps],
          ["参考坐标系", d.coverage.frame],
        ]);
        const z = panel(body, "巡检覆盖与定位", 8);
        const im = el("img", "report-img");
        im.alt = "归档巡检 odom 覆盖";
        im.loading = "lazy";
        im.src = asset("experiment-asset", {
          id: "patrol",
          file: "semantic-odom.png",
        });
        z.append(im);
        const f = panel(body, "有依据的覆盖指标", 4);
        kv(f)(
          Object.entries(d.coverage).filter(([, v]) => typeof v === "number"),
        );
        publish(f, "导出巡检报告", {
          source: "validation/patrol/mission/survey-summary.json",
          data: d,
        });
      } else if (tab === "experiments") {
        const d = await project("algorithm", "room-comparison.csv", sig);
        if (disposed) return;
        const p = panel(
          body,
          "同场景运行 A/B 对比",
          12,
          "来源 room-comparison.csv · 版本、场景及阶段决定可比范围",
        );
        const choices = d.map((r, i) => [i, r.scene + " / " + r.version]);
        const a = select("实验 A", choices, draw),
          b = select("实验 B", choices, draw);
        b.selectedIndex = Math.min(1, d.length - 1);
        p.firstChild.append(a, b);
        const msg = note(p, "");
        const rows = table(p, ["指标", "A", "B", "B − A", "相对变化"], {
          limit: 12,
        });
        const graph = panel(body, "定位误差与独立真值", 6),
          truth = await project("algorithm", "room-accuracy.json", sig);
        if (disposed) return;
        const e = truth.evaluation || {};
        kv(graph)([
          ["任务", e.mission_id],
          ["坐标配准 x/y/yaw", e.world_from_map_xy_yaw?.join(", ")],
          ["匹配门限 m", e.match_gate_m],
          ["逐件匹配", e.matched],
          ["漏报 / 误报", e.missed + " / " + e.false_positive],
          ["参考", truth.scope],
        ]);
        const n = panel(body, "已匹配物体的实测误差", 6);
        table(n, ["编号", "类别", "误差 m", "观测帧"])(
          (e.matches || []).map((m) => [
            m.id,
            m.label,
            m.error_m,
            m.observation_frames,
          ]),
        );
        function draw() {
          const A = d[+a.value],
            B = d[+b.value];
          if (!A || !B) return;
          set(
            msg,
            "场景 " +
              A.scene +
              " / " +
              B.scene +
              " · 阶段 " +
              A.state +
              " / " +
              B.state +
              " · " +
              (A.scene === B.scene && A.state === B.state
                ? "同名场景及状态；其余条件见源文件"
                : "实验条件不同，数值仅并列展示"),
          );
          const metrics = [
            "distance_m",
            "elapsed_sim_s",
            "plans",
            "planning_failures",
            "backtracks",
            "frontier_visits",
            "home_error_m",
            "process_cpu_percent_since_start",
            "process_peak_rss_kib",
          ];
          const same = A.scene === B.scene && A.state === B.state;
          rows(
            metrics.map((k) => {
              const x = A[k] !== "" ? Number(A[k]) : NaN,
                y = B[k] !== "" ? Number(B[k]) : NaN;
              return [
                k,
                fmt(x, 3),
                fmt(y, 3),
                same ? fmt(y - x, 3) : "条件不同",
                same && x !== 0 && valid(x) && valid(y)
                  ? fmt((100 * (y - x)) / x, 2) + "%"
                  : "—",
              ];
            }),
          );
        }
        draw();
        const [scenes, braking, parameters] = await Promise.all(
          [
            "scene-comparison.csv",
            "braking-comparison.csv",
            "parameter-comparison.csv",
          ].map((file) => project("algorithm", file, sig)),
        );
        if (disposed) return;
        table(
          panel(
            body,
            "场景规划与可观测覆盖",
            12,
            "scene-comparison.csv · 覆盖分母为该场景可观测自由网格",
          ),
          [
            "场景",
            "版本",
            "终态",
            "规划轮数",
            "障碍停车",
            "实走 m",
            "已测 / 可观测自由格",
            "覆盖 %",
          ],
          { search: "搜索场景或版本", limit: 6, key: (r) => r[0] + "/" + r[1] },
        )(
          scenes.map((s) => [
            s.scene,
            s.version,
            s.state,
            s.plan_rounds,
            s.obstacle_stops,
            s.physical_travel_m,
            s.mapped_observable_cells + " / " + s.observable_free_cells,
            Number(s.observable_free_cells) > 0
              ? fmt(
                  (100 * Number(s.mapped_observable_cells)) /
                    Number(s.observable_free_cells),
                  2,
                )
              : "—",
          ]),
        );
        table(
          panel(
            body,
            "制动规划检验",
            6,
            "braking-comparison.csv · 归档回放测量",
          ),
          ["版本", "地图龄期 s", "拒绝", "限速步数", "实走 m", "父节点误差 m"],
        )(
          braking.map((s) => [
            s.version,
            s.map_age_s,
            s.braking_rejections,
            s.speed_limited_ticks,
            s.traveled_m,
            s.parent_error_m,
          ]),
        );
        table(
          panel(body, "实验参数差异", 6, "parameter-comparison.csv"),
          ["参数", "基线", "修订"],
          { search: true, limit: 6 },
        )(parameters.map((s) => [s.parameter, s.baseline, s.revised]));
        publish(p, "导出所选实验", {
          source: "room-comparison.csv",
          get pair() {
            return [d[+a.value], d[+b.value]];
          },
        });
      } else {
        const d = await project("bench", "benchmark-rk3576.json", sig);
        if (disposed) return;
        const p = panel(
            body,
            "视觉工作负载与监控开销",
            8,
            "既有板端实验 · 相同批次内按开关对照",
          ),
          q = panel(body, "实验条件", 4);
        kv(q)([
          ["设备", d.model],
          ["系统", d.os],
          ["Git", d.base_commit],
          ["预热输出数", d.warmup_outputs_per_stage],
          ["遥测周期 ms", d.agent_period_ms],
        ]);
        table(p, [
          "批次",
          "监控",
          "输入 Hz",
          "输出 Hz",
          "推理 P50/P95/P99 ms",
          "遥测 B/s",
          "样本数",
        ])(
          Object.entries(d.runs).flatMap(([k, v]) =>
            ["off", "on"].map((stage) => [
              k,
              stage,
              v.input_hz_target,
              v[stage].received_hz,
              v[stage].inference_ms?.join(" / "),
              v[stage].telemetry_Bps,
              v[stage].outputs,
            ]),
          ),
        );
        if (
          catalog
            .find((s) => s.id === "bench")
            ?.files.some((f) => f.name === "dashboard-v2.1/verification.json")
        ) {
          const check = await project(
            "bench",
            "dashboard-v2.1/verification.json",
            sig,
          );
          if (disposed) return;
          const sample = check.rknn,
            recent = panel(
              body,
              "本次 V2.1 板端复测",
              12,
              sample.started_utc +
                " · " +
                sample.model +
                " · 目标输入 " +
                sample.input_hz_target +
                " Hz / 输出上限 " +
                sample.output_limit_hz +
                " Hz",
            );
          table(recent, [
            "模式",
            "窗口 s",
            "实收数 / Hz",
            "推理 P50 / P95 / P99 ms",
            "本机响应 P95 ms",
            "遥测 B/s",
            "Agent 单核 %",
          ])(
            ["off", "on"].map((k) => [
              k,
              sample[k].seconds,
              sample[k].outputs + " / " + fmt(sample[k].received_hz, 3),
              sample[k].inference_ms.join(" / "),
              fmt(sample[k].local_latency_p95),
              fmt(sample[k].telemetry_Bps),
              fmt(sample[k].agent_cpu_mean),
            ]),
          );
          if (check.navigation_replay)
            table(
              panel(
                body,
                "探索离线开关对照",
                12,
                check.navigation_replay.scene,
              ),
              [
                "轮次 / 监控",
                "耗墙钟 s",
                "进程 CPU s",
                "峰值 RSS KiB",
                "规划 / 失败",
                "距离 m",
                "终态",
              ],
            )(
              check.navigation_replay.runs.map((r, i) => [
                i + 1 + " / " + r.mode,
                r.wall_s,
                r.cpu_s,
                r.peak_rss_kib,
                r.plans + " / " + r.planning_failures,
                fmt(r.distance_m, 3),
                r.state,
              ]),
            );
        }
        const cost = await project("bench", "collection-rk3576.json", sig);
        if (disposed) return;
        const cp = panel(body, "录制配置实测", 12);
        const modes = cost.averages || {};
        if (Object.keys(modes).length)
          table(cp, [
            "模式",
            "轮数",
            "板端采集单核 %",
            "PC 采集单核 %",
            "视觉 Hz",
            "控制回调工作 P99 ms",
          ])(
            Object.entries(modes).map(([k, v]) => [
              k,
              v.repetitions,
              fmt(v.robot_collection_cpu_one_core_pct, 2),
              fmt(v.pc_collection_cpu_one_core_pct, 2),
              fmt(v.vision_hz),
              fmt(v.timer_work_p99_ms),
            ]),
          );
        const raw = el("details");
        raw.append(
          el("summary", "", "展开采集测量原始记录"),
          el("pre", "code", JSON.stringify(cost, null, 2)),
        );
        cp.append(raw);
        publish(p, "导出性能报告", {
          source: "validation/robotscope/benchmark-rk3576.json",
          data: d,
        });
      }
      set(status, "已读取归档实验结果 · 独立于遥测回放时间");
    } catch (e) {
      if (!disposed) set(status, e.message);
    }
  }
  load();
  return {
    update() {
      if (tab === "reports" && lastMission !== S.mission) {
        lastMission = S.mission;
        controls.abort();
        controls = new AbortController();
        body.replaceChildren();
        load();
      }
    },
    dispose() {
      disposed = true;
      cleanupLab?.();
      controls.abort();
    },
  };
}

function lab(root) {
  const box = panel(root, "时延实验室", 12, "只读归档 · 两组使用同一测量口径");
  box.classList.add("lab");
  const line = el("div", "profile-actions"),
    body = el("div"),
    status = note(box, "正在读取实验…");
  box.append(line, body);
  let req;
  function render(doc) {
    body.replaceChildren();
    const [a, b] = doc.groups;
    const small = Math.min(a.stats.n, b.stats.n) < 100;
    set(
      status,
      [
        doc.simulated ? "隔离仿真" : "本机实测",
        doc.measurement,
        doc.environment.clock,
        small ? "样本量不足，分位数可信度有限" : "近秩分位数",
      ].join(" · "),
    );
    const rows = [
      ["有效样本", "个", (g) => g.stats.n],
      ["平均值", "ms", (g) => g.stats.mean],
      ...[50, 95, 99].map((q) => [
        "P" + q,
        "ms",
        (g) => g.stats.percentiles[q],
      ]),
      ["最大观测值", "ms", (g) => g.stats.max],
      ["耗时标准差", "ms", (g) => g.stats.stddev],
      [
        "截止期违约率",
        "%",
        (g) =>
          valid(g.metrics.deadline_miss_rate)
            ? g.metrics.deadline_miss_rate * 100
            : null,
      ],
      [
        "丢帧率",
        "%",
        (g) =>
          valid(g.metrics.frame_drop_rate)
            ? g.metrics.frame_drop_rate * 100
            : null,
      ],
      ["输出帧率", "帧/秒", (g) => g.metrics.fps],
      [
        ["backend", "monitor"].includes(doc.kind)
          ? "视觉 CPU 中位数"
          : "单核 CPU 占用",
        "%",
        (g) => g.metrics.cpu_pct,
      ],
      ["峰值常驻内存", "MiB", (g) => g.metrics.peak_rss_mib],
      ["遥测流量", "B/s", (g) => g.metrics.telemetry_Bps],
      [
        "任务成功率",
        "%",
        (g) =>
          valid(g.metrics.success_rate) ? 100 * g.metrics.success_rate : null,
      ],
    ];
    const view = rows
      .map(([k, u, read]) => {
        const x = read(a),
          y = read(b),
          change = valid(x) && valid(y) ? y - x : null;
        return [k, u, x, y, change];
      })
      .filter((r) => valid(r[2]) || valid(r[3]));
    const cols = ["指标", "单位", a.name, b.name, "变化量（后组 − 前组）"];
    const mid =
      {
        backend: "vision.inference_ms",
        sampling: "agent.collect_ms",
        stop: "actuation.command_to_zero_velocity_ms",
        pressure: "control.response_ms",
        planning: "control.response_ms",
      }[doc.kind] || "tracing.processing_ms";
    table(body, cols, { limit: 18 })(
      view.map(([k, u, x, y, z]) => [
        {
          text: k,
          help: metricHelp(
            mid,
            () => ({
              meaning: doc.measurement + " · " + k,
              unit: u,
              n: a.stats.n + " / " + b.stats.n,
              formula: k.startsWith("P")
                ? "升序第 ⌈样本数 × " + k.slice(1) + "%⌉ 个值"
                : k === "耗时标准差"
                  ? "各时延偏离均值的平方均值开方"
                  : "读取两组独立原始观测并计算" + k + "，变化量为后组减前组",
              window: doc.created_utc,
              source: "时延实验室 · " + doc.title,
            }),
            k,
          ),
        },
        u,
        fmt(x, 4),
        fmt(y, 4),
        fmt(z, 4),
      ]),
    );
    note(
      body,
      "时延变化量为负表示本次观测耗时下降。未验证任务等价性时，请结合丢帧率、输入和运行环境解读。横轴为各组样本序号。",
    );
    chart(
      body,
      doc.groups.map((g) => ({ name: g.name, data: g.raw.map((r) => r.ms) })),
      "耗时 · ms",
    );
    const actions = el("div", "profile-actions");
    actions.append(
      button("导出中文实验报告", () =>
        saveJson("时延实验报告.json", {
          实验名称: doc.title,
          测量对象: doc.measurement,
          运行时间: doc.created_utc,
          环境标注: doc.simulated ? "隔离仿真" : "本机实测",
          对照列: cols,
          实测结果: view,
          样本提示: status.textContent,
          原始记录: doc,
        }),
      ),
      button("导出原始记录", () => saveJson("latency-lab.json", doc)),
    );
    body.append(actions);
    raw(body, "实验配置与环境", () => ({
      环境: doc.environment,
      参数: doc.parameters,
      各组: doc.groups.map((g) => ({
        名称: g.name,
        指标: g.metrics,
        来源: g.source,
      })),
    }));
  }
  async function load(id) {
    req?.abort();
    const c = (req = new AbortController());
    try {
      if (!id) {
        const list = await api("lab", {}, c.signal);
        if (c.signal.aborted) return;
        if (!list.length) {
          set(
            status,
            "暂无有效样本 · 使用 scripts/run lab 在隔离环境保存实验。",
          );
          return;
        }
        const chosen = select(
          "实验归档",
          list.map((d) => [d.id, d.title + " · " + ts(Date.parse(d.utc))]),
          load,
        );
        line.replaceChildren(field("选择对照实验", chosen));
        id = chosen.value;
      }
      body.replaceChildren();
      const doc = await api("lab", { id }, c.signal);
      if (!c.signal.aborted) render(doc);
    } catch (e) {
      if (!c.signal.aborted) set(status, "实验读取失败 · " + e.message);
    }
  }
  load();
  return () => req?.abort();
}
