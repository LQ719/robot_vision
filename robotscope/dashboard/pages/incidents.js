import { S } from "../core/store.js";
import { api } from "../core/api.js";
import {
  clock,
  ts,
  fmt,
  mib,
  duration,
  names,
  severity,
  windowState,
  levelTone,
  metric,
  valid,
  processAt,
  processKey,
} from "../core/metrics.js";
import {
  panel,
  el,
  set,
  button,
  badge,
  kv,
  raw,
  note,
  select,
} from "../components/ui.js";
import { table } from "../components/tables.js";
import { plot, line } from "../components/charts.js";

const triggers = (i) => {
  try {
    return JSON.parse(i.triggers || "[]");
  } catch {
    return [];
  }
};
const facts = {
  process_disappeared: "相邻两次观测之间失去该进程实例。",
  process_exited: "采集器在 /proc 中读到了记录所示的内核退出状态。",
  cpu_high: "系统 CPU 利用率满足 Agent 配置的连续超阈条件。",
  rss_growth: "采集器报告该进程在配置窗口内的 RSS 增量超阈。",
  fd_high: "采集器报告文件描述符数达到配置阈值。",
  link_lost: "接收端记录了遥测连接断开。",
  stop_feedback_missing: "观察器记录了零速请求后的停车核验缺失。",
};
export function incidents(root, actions) {
  const listPanel = panel(root, "故障记录", 12, "窗口按设备与 Agent 实例归档");
  if (S.status.public_archive)
    note(
      listPanel,
      "公开归档未收录故障黑匣子与原始产物，不能据此判定没有故障。",
    );
  const list = table(
    listPanel,
    [
      "触发时间",
      "严重度",
      "触发事件",
      "设备 / 实例",
      "关联 PID",
      "窗口状态",
      "前 / 后覆盖",
      "归档",
      "事件编号",
    ],
    { search: "搜索故障", key: (r) => r.at(-1).text },
  );
  const detailBox = el("div", "grid span-12");
  root.append(detailBox);
  detailBox.hidden = true;
  const archivePanel = panel(root, "诊断归档", 12, "CLI 采集产物"),
    archives = table(archivePanel, ["记录时间", "设备", "工具", "归档路径"], {
      empty:
        "当前范围没有已登记的诊断产物。可在目标主机使用 run diagnose 查询可用工具。",
    });
  let selected = null,
    controller = null,
    detail = null,
    updateDetail = null,
    plots = [],
    disposed = false,
    keepBytes = 0;
  const drop = () => {
    plots.forEach((p) => p.dispose());
    plots = [];
  };
  async function readPage(id, more = false) {
    controller?.abort();
    controller = new AbortController();
    const signal = controller.signal;
    if (!more) {
      selected = id;
      detail = null;
      keepBytes = 0;
      drop();
      detailBox.replaceChildren();
      detailBox.hidden = false;
      note(detailBox, "正在读取故障证据…");
    }
    try {
      const d = await api(
        "incident",
        {
          session: S.session,
          id,
          focus: more ? null : 1,
          after: more ? detail.records.at(-1)?.id : null,
          limit: 32,
        },
        signal,
      );
      if (disposed || signal.aborted || selected !== id) return;
      if (!d) {
        detailBox.replaceChildren();
        note(detailBox, "故障窗口已回收或当前会话不可见");
        return;
      }
      keepBytes += JSON.stringify(d.records).length;
      const rows = more ? [...detail.records, ...d.records] : d.records;
      detail = {
        ...d,
        records: rows,
        focus_records: d.focus_records ?? detail?.focus_records ?? [],
      };
      if (!more) buildDetail();
      updateDetail();
    } catch (e) {
      if (!signal.aborted) note(detailBox, "读取失败 · " + e.message);
    }
  }
  function buildDetail() {
    drop();
    detailBox.replaceChildren();
    const i = detail,
      head = panel(detailBox, "故障窗口 · " + i.incident_id.slice(0, 12), 12);
    head.firstChild.append(
      button("在运行总览查看触发时刻", () =>
        actions.jump(i.at_ms, i.device, i.instance),
      ),
    );
    if (["2.1", "3.0", "3.1"].includes(S.status.version)) {
      const link = el("a", "download", "下载诊断报告");
      link.href =
        "/api/diagnostic-report?" +
        new URLSearchParams({ session: i.session, id: i.incident_id });
      link.download = "";
      head.firstChild.append(link);
    }
    if (["2.1", "3.0", "3.1"].includes(S.status.version))
      detailBox.prepend(head);
    const summary = kv(head),
      triggerEvents = triggers(i),
      target = triggerEvents.find((e) => e.pid != null);
    const traceLinks = new Map();
    for (const e of [
      ...triggerEvents,
      ...i.records.flatMap((r) => r.events || []),
    ])
      if (e.trace_id) traceLinks.set(e.trace_id, e);
    if (traceLinks.size) {
      const links = el("div", "profile-actions");
      for (const e of [...traceLinks.values()].slice(0, 12))
        links.append(
          button("关联链路 " + e.trace_id.slice(-10), () => {
            S.traceFocus = {
              trace: e.trace_id,
              span: e.span_id,
              t: i.at_ms,
              device: i.device,
              instance: i.instance,
              session: i.session,
            };
            actions.jump(i.at_ms, i.device, i.instance, "latency", i.session);
          }),
        );
      head.append(links);
    }
    const evidence = panel(detailBox, "故障前后资源", 12),
      drawings = el("div", "grid");
    evidence.append(drawings);
    const columns = [
      ["系统 CPU", "%", (r) => metric(r, "cpu")],
      [
        "系统可用内存",
        "MiB",
        (r) => {
          const v = metric(r, "available");
          return valid(v) ? v / 1048576 : null;
        },
      ],
      ["遥测心跳 RTT", "ms", (r) => metric(r, "rtt")],
      ["NPU 平均核心负载", "%", (r) => metric(r, "npu")],
      ["最高温区", "°C", (r) => metric(r, "temp")],
      [
        "非回环接收",
        "KiB/s",
        (r) => {
          const n = metric(r, "rx");
          return valid(n) ? n / 1024 : null;
        },
      ],
    ];
    let identity = null;
    const getP = (r) => (identity ? processAt(r, identity) : undefined);
    if (target)
      columns.push(
        [
          "进程 RSS",
          "MiB",
          (r) => {
            const n = getP(r)?.rss;
            return valid(n) ? n / 2 ** 20 : null;
          },
        ],
        ["文件描述符", "个", (r) => getP(r)?.fd?.count],
        ["进程 CPU", "%", (r) => getP(r)?.cpu_pct],
        ["线程数", "个", (r) => getP(r)?.threads],
      );
    for (const [label, u] of columns)
      plots.push(plot(panel(drawings, label, 6), { unit: u, height: 115 }));
    const compare = table(panel(detailBox, "触发前后采样对照", 12), [
      "位置",
      "接收时间",
      "序号",
      "CPU %",
      "RSS MiB",
      "FD",
      "线程",
      "ROS 观察器",
    ]);
    const business = table(
      panel(detailBox, "触发附近的 ROS 2 观测", 12),
      [
        "接收时间",
        "任务状态",
        "视觉结果话题",
        "输出 FPS",
        "推理 ms",
        "超时话题",
      ],
      { limit: 4, empty: "在已载触发上下文中没有有效 ROS 2 快照" },
    );
    const chain = panel(detailBox, "故障证据链", 7),
      ev = kv(chain);
    const checks = panel(detailBox, "核查线索", 5),
      ul = el("ul");
    if (["2.1", "3.0", "3.1"].includes(S.status.version)) {
      head.after(chain, checks);
    }
    for (const clue of i.clues || []) ul.append(el("li", "", clue));
    checks.append(ul);
    if (!ul.children.length) note(checks, "查看同时段的独立日志与设备记录。");
    const log = table(
      panel(detailBox, "窗口事件与原始日志", 12),
      ["接收时间", "级别", "事件类型", "PID", "原始线索"],
      { search: "搜索窗口证据" },
    );
    const artifacts = table(
      panel(detailBox, "关联诊断产物", 12),
      ["时间", "工具", "路径"],
      { empty: "尚无关联归档。GDB、perf 和 strace 由本机 CLI 显式采集。" },
    );
    const rawPanel = panel(detailBox, "保存的原始记录", 12),
      selectRow = select("原始样本编号", [], () => updateRaw()),
      count = el("span", "meta"),
      next = button("下一页故障样本", () => readPage(i.incident_id, true));
    const bar = el("div", "actions");
    bar.append(count, next, selectRow);
    rawPanel.append(bar);
    const updateRaw = raw(rawPanel, "查看窗口内的原始采样", () =>
      detail.records.find((r) => String(r.id) === selectRow.value),
    );
    updateDetail = () => {
      const i = detail,
        rows = i.records;
      const evidenceRows = [
        ...new Map(
          [...i.focus_records, ...rows].map((r) => [r.id, r]),
        ).values(),
      ].sort((a, b) => a.id - b.id);
      const samples = evidenceRows.filter((r) => r.kind === "sample");
      const exact = target?.detail?.match(/start_ticks=(\d+)/);
      const near = exact
        ? null
        : [...samples]
            .reverse()
            .find(
              (r) =>
                r.id <= i.first_id &&
                r.data?.processes?.some((p) => p.pid === target?.pid),
            );
      const proc = near?.data?.processes?.find((p) => p.pid === target?.pid);
      identity = exact
        ? JSON.stringify([target.pid, Number(exact[1])])
        : proc?.start_ticks != null
          ? processKey(proc)
          : null;
      const opts = {
        from: i.start_ms ?? rows[0]?.received_ms,
        to: i.end_ms ?? rows.at(-1)?.received_ms,
        cursor: S.mode === "history" ? S.at : null,
        marks: [{ at: i.at_ms, tone: "error", label: "首次触发" }],
        seek: (t) => actions.jump(t, i.device, i.instance),
      };
      columns.forEach(([label, , get], j) =>
        plots[j]([line(samples, label, get)], opts),
      );
      const cfg =
        samples.find((r) => r.data?.metadata?.parameters)?.data.metadata
          .parameters || {};
      const reported = {
        cpu_high: ["cpu_warn", "cpu_seconds"],
        rss_growth: ["rss_growth_mib", "growth_seconds"],
        fd_high: ["fd_warn"],
        thread_high: ["thread_warn"],
      };
      const thresholds = [
        ...new Set(triggerEvents.flatMap((e) => reported[e.type] || [])),
      ]
        .filter((k) => cfg[k] != null)
        .map((k) => k + "=" + cfg[k])
        .join(" · ");
      summary([
        [
          "归档窗口配置 前 / 后",
          i.configured_window_ms
            ? duration(i.configured_window_ms.pre) +
              " / " +
              duration(i.configured_window_ms.post)
            : "旧档未记录配置",
        ],
        [
          "根因证据",
          "触发表示观察到了条件；需以同一实例的故障前后样本和业务反馈核实原因。",
        ],
        ["采样内告警配置", thresholds || "此触发无已记录的数值阈值"],
        [
          "触发条件",
          triggerEvents
            .map((e) => (names[e.type] || e.type) + " · " + e.detail)
            .join(" / "),
        ],
        ["设备 / 实例", i.device + " / " + i.instance],
        [
          "窗口采样缺口",
          !i.gaps
            ? "未统计"
            : i.gaps.count
              ? i.gaps.count +
                " 段 · " +
                i.gaps.intervals
                  .slice(0, 4)
                  .map((g) => clock(g.start_ms) + "–" + clock(g.end_ms))
                  .join(" · ")
              : "窗口内未见序号缺口或超长接收间隔",
        ],
        ["首次 / 最后触发", ts(i.at_ms) + " / " + ts(i.last_trigger_ms)],
        [
          "故障前 / 后实际覆盖",
          duration(i.coverage?.pre_ms) + " / " + duration(i.coverage?.post_ms),
        ],
        [
          "实际采样 / 触发前后样本",
          fmt(i.sample_coverage?.samples, 0) +
            " 个 · 前 " +
            fmt(i.sample_coverage?.before, 0) +
            " / 后 " +
            fmt(i.sample_coverage?.after, 0),
        ],
        [
          "采样实际覆盖（前 / 后）",
          duration(i.sample_coverage?.pre_ms) +
            " / " +
            duration(i.sample_coverage?.post_ms),
        ],
        [
          "保存记录 / 窗口状态",
          fmt(i.coverage?.records, 0) + " 条 · " + windowState(i.state),
        ],
        [
          "关联进程实例",
          identity
            ? i.session +
              " / " +
              i.device +
              " / " +
              i.instance +
              " / " +
              identity
            : target
              ? "仅有 PID " + target.pid
              : "未指定进程",
        ],
      ]);
      const before = samples.filter((r) => r.id < i.first_id).at(-1),
        at = samples.find((r) => r.id === i.first_id),
        after = samples.find((r) => r.id > i.last_trigger_id);
      compare(
        [
          ["前一采样", before],
          ["触发采样", at],
          ["后一采样", after],
        ].map(([k, r]) => [
          k,
          ts(r?.received_ms),
          r?.seq,
          fmt(metric(r, "cpu")),
          mib(getP(r)?.rss),
          getP(r)?.fd?.count,
          getP(r)?.threads,
          r?.data?.ros?.available
            ? "快照可用"
            : r?.data?.ros?.reason || "暂无已载样本",
        ]),
      );
      business(
        [before, at, after]
          .filter((r) => r?.data?.ros?.available)
          .flatMap((r) => {
            const ros = r.data.ros,
              streams = Object.entries(ros.vision || {}).filter(
                ([topic]) => !ros.rates?.[topic]?.timeout,
              ),
              topics = Object.entries(ros.rates || {})
                .filter(([, v]) => v.timeout)
                .map(([k]) => k);
            return (streams.length ? streams : [["—", {}]]).map(
              ([topic, v]) => [
                ts(r.received_ms),
                ros.values?.["/exploration/status"]?.state,
                topic,
                fmt(v.detection_fps),
                fmt(v.inference_ms),
                topics.join(", ") || "无已报告超时",
              ],
            );
          }),
      );
      ev([
        [
          "已确认事实",
          triggerEvents
            .map(
              (e) => facts[e.type] || "观察器记录 " + e.type + " · " + e.detail,
            )
            .join(" "),
        ],
        [
          "相关观测",
          "已载 " +
            samples.length +
            " 个资源样本，" +
            evidenceRows.reduce((n, r) => n + (r.events?.length || 0), 0) +
            " 条事件。",
        ],
        [
          "可能原因",
          target
            ? "正常生命周期结束或进程重启均需与进程日志核对。"
            : "需结合窗口内的独立证据判断。",
        ],
        [
          "尚待验证",
          target
            ? "退出码、信号、OOM 或 core 记录；内存和 FD 增长原因。"
            : "触发源、业务影响及恢复时刻。",
        ],
      ]);
      log(
        evidenceRows.flatMap((r) =>
          (r.events || []).map((e) => [
            clock(r.received_ms),
            badge(e.level, levelTone(e.level)),
            e.type,
            e.pid,
            e.detail,
          ]),
        ),
      );
      artifacts(i.artifacts.map((a) => [ts(a.at_ms), a.tool, a.path]));
      const keep = selectRow.value;
      selectRow.replaceChildren(
        ...rows.map((r) => new Option("#" + r.id + " · " + r.kind, r.id)),
      );
      if (keep) selectRow.value = keep;
      next.hidden = !i.more;
      next.disabled = keepBytes >= 24 * 2 ** 20;
      set(
        count,
        "已载 " +
          rows.length +
          " / " +
          i.coverage.records +
          " 条" +
          (next.disabled ? " · 已达浏览器明细预算，可使用 CLI 导出" : ""),
      );
      updateRaw();
    };
  }
  return {
    update(c) {
      if (S.openIncident) {
        const id = S.openIncident;
        S.openIncident = null;
        readPage(id);
      }
      list(
        c.incidents.map((i) => {
          const t = triggers(i),
            level = severity(t);
          return [
            clock(i.at_ms),
            badge(level, levelTone(level)),
            t.map((e) => names[e.type] || e.type).join("、"),
            i.device + " / " + i.instance.slice(0, 8),
            t
              .map((e) => e.pid)
              .filter((p) => p != null)
              .join(", ") || "—",
            badge(windowState(i.state), i.state === "open" ? "warn" : "info"),
            duration(i.coverage?.pre_ms) +
              " / " +
              duration(i.coverage?.post_ms),
            i.archives ?? "—",
            {
              text: i.incident_id.slice(0, 12),
              action: () => readPage(i.incident_id),
            },
          ];
        }),
      );
      archives(S.artifacts.map((a) => [ts(a.at_ms), a.device, a.tool, a.path]));
      const update = S.incidents.find((i) => i.incident_id === selected);
      if (
        detail &&
        update &&
        (update.state !== detail.state ||
          update.coverage?.records !== detail.coverage?.records)
      ) {
        Object.assign(detail, {
          state: update.state,
          coverage: update.coverage,
          sample_coverage: update.sample_coverage,
          end_ms: update.end_ms,
          last_trigger_ms: update.last_trigger_ms,
          last_trigger_id: update.last_trigger_id,
        });
        detail.more = detail.records.length < detail.coverage.records;
        updateDetail();
      }
    },
    dispose() {
      disposed = true;
      controller?.abort();
      drop();
    },
  };
}
