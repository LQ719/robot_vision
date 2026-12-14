import { S, scope, within } from "../core/store.js";
import { api } from "../core/api.js";
import {
  fmt,
  mib,
  clock,
  scale,
  sumKnown,
  states,
  processKey,
  processAt,
  valid,
} from "../core/metrics.js";
import {
  el,
  set,
  panel,
  kv,
  select,
  cards,
  ranks,
  drawer,
  raw,
  badge,
  note,
} from "../components/ui.js";
import { table } from "../components/tables.js";
import { plot, line, options } from "../components/charts.js";
const state = (s) => (states[s] ? s + " · " + states[s] : s || "未知");
const label = (p) => p.pid + " · " + (p.name || "不可读");
const fdColors = ["blue", "teal", "amber", "purple", "pink", "gray"];
function fdStack(parent, fd) {
  if (!fd?.types) {
    note(parent, fd?.reason || "未采集 FD 类型");
    return;
  }
  const bar = el("div", "stack"),
    key = el("div", "bars-key");
  const entries = Object.entries(fd.types).sort((a, b) => b[1] - a[1]);
  entries.forEach(([k, n], i) => {
    const s = el("span");
    s.style.flexGrow = String(n);
    s.style.backgroundColor = "var(--" + fdColors[i % fdColors.length] + ")";
    s.title = k + " · " + n;
    bar.append(s);
  });
  set(
    key,
    entries.map(([k, v]) => k + " " + v).join("  ·  ") +
      "  |  分类采样年龄 " +
      fmt(fd.age_ms, 0) +
      " ms",
  );
  parent.append(bar, key);
}
export function processes(root, actions) {
  let current,
    threadState = "";
  const top = cards(root, [
    ["监控进程", "process", "blue"],
    ["线程总数", "network", "purple"],
    ["CPU 最高", "pulse", "teal"],
    ["RSS 最大", "memory", "amber"],
    ["FD 总数", "collection", "blue"],
  ]);
  const cpu = ranks(
      panel(root, "CPU 使用排行", 4, "一核 100% · 满刻度按整核扩展"),
    ),
    rss = ranks(panel(root, "常驻内存排行", 4, "相对当前榜首 · MiB")),
    fd = ranks(panel(root, "文件描述符排行", 4, "相对当前榜首 · 个"));
  let lifecycleRequest;
  if (["2.1", "3.0", "3.1"].includes(S.status.version)) {
    const archive = panel(
      root,
      "历史进程生命周期",
      12,
      "包括当前已经退出的启动实例",
    );
    const message = note(archive, "按当前设备、Agent 实例和时间范围查询。");
    const rows = table(
      archive,
      [
        "PID / 启动标识",
        "进程",
        "首末观测",
        "采样数",
        "峰值 CPU",
        "峰值 RSS",
        "跳转",
      ],
      { limit: 6 },
    );
    const load = document.createElement("button");
    load.textContent = "查询已观测进程";
    archive.firstChild.append(load);
    load.onclick = async () => {
      lifecycleRequest?.abort();
      const ctrl = new AbortController();
      lifecycleRequest = ctrl;
      const end = current?.time;
      rows([]);
      set(message, "正在读取历史进程记录…");
      load.disabled = true;
      try {
        const result = await api(
          "lifecycles",
          { ...scope(), ...within(), to: end },
          ctrl.signal,
        );
        if (ctrl.signal.aborted) return;
        set(
          message,
          "截至 " +
            clock(end) +
            " · 末次观测仅表示采样边界" +
            (result.truncated ? " · 显示最近 500 个实例" : ""),
        );
        rows(
          result.items.map((p) => [
            p.pid + " / " + p.start_ticks,
            p.name,
            clock(p.first_ms) + " – " + clock(p.last_ms),
            p.samples,
            fmt(p.peak_cpu) + "%",
            mib(p.peak_rss) + " MiB",
            {
              text: "查看末次观测",
              action: () =>
                actions.jump(p.last_ms, S.device, S.instance, "process"),
            },
          ]),
        );
      } catch (e) {
        if (!ctrl.signal.aborted) set(message, e.message);
      } finally {
        if (!ctrl.signal.aborted) load.disabled = false;
      }
    };
  }
  const graphs = [
    plot(panel(root, "进程 CPU 趋势", 6), { unit: "%" }),
    plot(panel(root, "进程 RSS 趋势", 6), { unit: "MiB" }),
  ];
  const list = table(
    panel(root, "被监控的进程", 12, "仅 Agent 配置命中的进程集合"),
    [
      "PID / PPID",
      "名称",
      "状态",
      "CPU %",
      "RSS MiB",
      "VmSize MiB",
      "线程",
      "FD",
      "读取 / 写入 MiB",
      "小 / 大缺页",
    ],
    { search: "搜索进程", key: (r) => r[0].text },
  );
  const threadPanel = panel(root, "线程采样分析", 12, "周期快照 · 单核 CPU");
  threadPanel.firstChild.append(
    select(
      "筛选线程状态",
      [
        ["", "全部状态"],
        ...Object.entries(states).map(([k, v]) => [k, k + " · " + v]),
      ],
      (v) => {
        threadState = v;
        update(current);
      },
    ),
  );
  const threads = table(
    threadPanel,
    [
      "PID",
      "TID",
      "线程名",
      "状态",
      "CPU %",
      "调度策略 / 优先级",
      "主动 / 被动切换",
    ],
    { search: "搜索线程", key: (r) => r[0] + "/" + r[1], limit: 10 },
  );
  const heat = panel(
      root,
      "线程 CPU 热力图",
      12,
      "最近 24 次采样 · 当前 前 8 个线程",
    ),
    heatBody = el("div", "heatmap");
  heat.append(heatBody);
  const fdTypes = panel(root, "描述符分类", 6),
    fdBody = el("div");
  fdTypes.append(fdBody);
  const total = plot(panel(root, "FD 总量趋势", 6), { unit: "个" });
  function matches(e, key, c) {
    const [pid, ticks] = JSON.parse(key);
    if (e.pid !== pid || e.device !== S.device || e.instance !== S.instance)
      return false;
    if (e.type === "process_disappeared")
      return e.detail === "last start_ticks=" + ticks;
    return Boolean(
      processAt(
        c.rows.find((r) => r.id === e.id),
        key,
      ),
    );
  }
  function show(p) {
    const key = processKey(p),
      c = current;
    drawer(label(p), (body) => {
      const summary = kv(panel(body, "进程实例", 12));
      summary([
        [
          "会话 / 设备 / 实例",
          S.session + " / " + S.device + " / " + S.instance,
        ],
        ["PID / start_ticks", p.pid + " / " + (p.start_ticks ?? "未采集")],
        ["状态", state(p.state)],
        ["资源 / 线程采样时龄 ms", fmt(p.age_ms) + " / " + fmt(p.tasks_age_ms)],
        ["主线程累计执行 ms", fmt(scale(p.scheduler?.runtime_ns, 1e6), 3)],
        [
          "主线程累计排队 ms",
          p.sched_wait_enabled
            ? fmt(scale(p.scheduler?.wait_ns, 1e6), 3)
            : "内核未启用或无权限",
        ],
        ["主线程 CPU 亲和性", p.context?.affinity],
        ["深度调度采集", p.sched_deep ? "已开启" : "未开启或已到期"],
        ["命令行", p.cmdline ?? "未开启采集或不可读"],
        ["快照时刻", clock(c.last?.received_ms)],
        [
          "线程采样覆盖",
          p.tasks_enabled === false
            ? "已暂停或未启用"
            : p.tasks_partial
              ? "部分线程"
              : "已返回 " + (p.tasks?.length ?? "—") + " 个线程",
        ],
      ]);
      if (p.start_ticks == null) {
        note(body, p.reason || "缺少进程启动标识，无法关联历史。");
        return;
      }
      const plots = [];
      const draw = (name, unit, series) => {
        const pl = plot(panel(body, name, 12), { unit, height: 116 });
        pl(
          series,
          options(c, (t) => actions.jump(t, S.device, S.instance, "process")),
        );
        plots.push(pl);
      };
      draw("实例 CPU", "%", [
        line(c.rows, "CPU", (r) => processAt(r, key)?.cpu_pct),
      ]);
      draw("实例 RSS", "MiB", [
        line(c.rows, "RSS", (r) => scale(processAt(r, key)?.rss, 2 ** 20)),
      ]);
      draw(
        "上下文切换",
        "累计次",
        ["voluntary_ctxt_switches", "nonvoluntary_ctxt_switches"].map((k, i) =>
          line(
            c.rows,
            i ? "被动" : "主动",
            (r) => processAt(r, key)?.context?.[k],
          ),
        ),
      );
      draw(
        "FD 类型变化",
        "个",
        Object.keys(p.fd?.types || {}).map((k) =>
          line(c.rows, k, (r) => processAt(r, key)?.fd?.types?.[k]),
        ),
      );
      const rank = ranks(panel(body, "线程 CPU 排行", 12, "单核 100%"));
      rank(
        (p.tasks || [])
          .filter((t) => valid(t.cpu_pct))
          .sort((a, b) => b.cpu_pct - a.cpu_pct)
          .slice(0, 8)
          .map((t) => [t.tid + " " + t.name, t.cpu_pct]),
        "%",
      );
      fdStack(panel(body, "FD 类别", 12), p.fd);
      table(panel(body, "实例相关事件", 12), ["接收时间", "类型", "观测"])(
        c.events
          .filter((e) => matches(e, key, c))
          .map((e) => [clock(e.at_ms), e.type, e.detail]),
      );
      table(panel(body, "关联故障窗口", 12), ["时间", "故障编号", "窗口状态"])(
        c.incidents
          .filter((i) =>
            JSON.parse(i.triggers).some((e) =>
              matches(
                {
                  ...e,
                  id: i.first_id,
                  instance: i.instance,
                  device: i.device,
                },
                key,
                c,
              ),
            ),
          )
          .map((i) => [
            clock(i.at_ms),
            {
              text: i.incident_id.slice(0, 12),
              action: () => {
                document.getElementById("drawer").close();
                actions.jump(i.at_ms, i.device, i.instance, "incidents");
              },
            },
            i.state,
          ]),
      );
      raw(body, "进程原始快照", () => p);
      return () => plots.forEach((pl) => pl.dispose());
    });
  }
  let heatKey = "",
    fdsKey = "";
  function update(c) {
    if (!c) return;
    current = c;
    const all = Array.isArray(c.data.processes) ? c.data.processes : null;
    const ps = (all || []).filter((p) => !S.pid || p.pid === +S.pid);
    const topBy = (get) =>
      ps
        .filter((p) => valid(get(p)))
        .sort((a, b) => get(b) - get(a))
        .slice(0, 5);
    const pc = topBy((p) => p.cpu_pct),
      pr = topBy((p) => p.rss),
      pf = topBy((p) => p.fd?.count);
    const sum = (get) =>
      all && ps.every((p) => valid(get(p)))
        ? ps.reduce((v, p) => v + get(p), 0)
        : null;
    const range = c.rows.length
      ? clock(c.rows[0].received_ms) + " – " + clock(c.rows.at(-1).received_ms)
      : "无采样";
    top([
      [all ? ps.length : "—", "个", range],
      [
        fmt(
          sum((p) => p.threads),
          0,
        ),
        "个",
        "所选进程集合",
      ],
      [fmt(pc[0]?.cpu_pct), "%", pc[0] ? label(pc[0]) : "无 CPU 差分"],
      [mib(pr[0]?.rss), "MiB", pr[0] ? label(pr[0]) : "无 RSS 读数"],
      [
        fmt(
          sum((p) => p.fd?.count),
          0,
        ),
        "个",
        "所选进程合计",
      ],
    ]);
    cpu(
      pc.map((p) => [label(p), p.cpu_pct]),
      "%",
    );
    rss(
      pr.map((p) => [label(p), p.rss / 2 ** 20]),
      "MiB",
    );
    fd(
      pf.map((p) => [label(p), p.fd.count]),
      "个",
    );
    [pc, pr].forEach((items, j) =>
      graphs[j](
        items
          .filter((p) => p.start_ticks != null)
          .slice(0, 4)
          .map((p) =>
            line(c.rows, label(p), (r) =>
              j
                ? scale(processAt(r, processKey(p))?.rss, 2 ** 20)
                : processAt(r, processKey(p))?.cpu_pct,
            ),
          ),
        options(c, (t) => actions.jump(t, S.device, S.instance, "process")),
      ),
    );
    const maxCpu = Math.max(100, pc[0]?.cpu_pct || 0),
      maxRss = pr[0]?.rss || 1;
    list(
      ps.map((p) => [
        {
          text: p.pid + " / " + (p.ppid ?? "—"),
          sort: p.pid,
          action: () => show(p),
        },
        p.name || p.reason,
        state(p.state),
        { text: fmt(p.cpu_pct), sort: p.cpu_pct, pct: p.cpu_pct, max: maxCpu },
        { text: mib(p.rss), sort: p.rss, pct: p.rss, max: maxRss },
        mib(p.vsize),
        p.threads,
        p.fd?.count ?? p.fd?.reason,
        mib(p.io?.read_bytes) + " / " + mib(p.io?.write_bytes),
        fmt(p.minor_faults, 0) + " / " + fmt(p.major_faults, 0),
      ]),
    );
    const tasks = ps.flatMap((p) =>
      (p.tasks || [])
        .filter((t) => !threadState || t.state === threadState)
        .map((t) => [p, t]),
    );
    threads(
      tasks.map(([p, t]) => [
        p.pid,
        t.tid,
        {
          text: t.name,
          action: () =>
            drawer("线程 " + t.tid, (b) => {
              kv(b)([
                ["所属进程实例", label(p) + " / " + p.start_ticks],
                ["TID / start_ticks", t.tid + " / " + t.start_ticks],
                [
                  "调度策略 / 优先级",
                  fmt(t.policy, 0) + " / " + fmt(t.priority, 0),
                ],
                ["实时优先级", t.rt_priority],
                [
                  "累计 CPU 执行 ms",
                  fmt(scale(t.scheduler?.runtime_ns, 1e6), 3),
                ],
                [
                  "累计运行队列等待 ms",
                  valid(t.scheduler?.wait_ns)
                    ? fmt(scale(t.scheduler.wait_ns, 1e6), 3)
                    : "未提供",
                ],
                ["CPU 亲和性", t.context?.affinity],
                ["累计迁核次数", t.scheduler?.migrations],
                [
                  "次要 / 主要缺页",
                  fmt(t.minor_faults, 0) + " / " + fmt(t.major_faults, 0),
                ],
              ]);
              const pl = plot(panel(b, "线程上下文切换", 12), {
                unit: "累计次",
              });
              pl(
                ["voluntary_ctxt_switches", "nonvoluntary_ctxt_switches"].map(
                  (k, i) =>
                    line(
                      c.rows,
                      i ? "被动" : "主动",
                      (r) =>
                        processAt(r, processKey(p))?.tasks?.find(
                          (v) =>
                            v.tid === t.tid && v.start_ticks === t.start_ticks,
                        )?.context?.[k],
                    ),
                ),
                options(c),
              );
              return pl.dispose;
            }),
        },
        state(t.state),
        fmt(t.cpu_pct),
        fmt(t.policy, 0) + " / " + fmt(t.priority, 0),
        fmt(t.context?.voluntary_ctxt_switches, 0) +
          " / " +
          fmt(t.context?.nonvoluntary_ctxt_switches, 0),
      ]),
    );
    const hkey = [c.last?.id, S.pid, threadState, c.rows[0]?.id].join("/");
    if (heatKey !== hkey) {
      heatKey = hkey;
      const rows = tasks
        .filter(([, t]) => valid(t.cpu_pct))
        .sort(([, a], [, b]) => b.cpu_pct - a.cpu_pct)
        .slice(0, 8)
        .map(([p, t]) => {
          const row = el("div", "heat-row");
          row.append(el("span", "", String(t.tid)));
          for (const r of c.rows.slice(-24)) {
            const v = processAt(r, processKey(p))?.tasks?.find(
              (x) => x.tid === t.tid && x.start_ticks === t.start_ticks,
            )?.cpu_pct;
            const n = el("i", valid(v) ? "sample" : "missing");
            n.style.opacity = valid(v)
              ? String(0.2 + 0.8 * Math.min(1, v / 100))
              : "1";
            n.title = clock(r.received_ms) + " · " + fmt(v) + " %";
            row.append(n);
          }
          return row;
        });
      heatBody.replaceChildren(
        ...(rows.length
          ? rows
          : [el("p", "note", "尚无带 CPU 差分的线程快照")]),
      );
    }
    const fdSignature = JSON.stringify(ps.map((p) => [p.pid, p.fd]));
    if (fdsKey !== fdSignature) {
      fdsKey = fdSignature;
      fdBody.replaceChildren();
      for (const p of ps) {
        fdBody.append(el("strong", "", label(p)));
        fdStack(fdBody, p.fd);
      }
      if (!ps.length) note(fdBody, "暂无进程描述符快照");
    }
    total(
      [
        line(c.rows, "监控进程 FD", (r) => {
          const v = r.data?.processes;
          if (!Array.isArray(v)) return null;
          const selected = v.filter((p) => !S.pid || p.pid === +S.pid);
          return selected.length
            ? sumKnown(selected.map((p) => p.fd?.count))
            : S.pid
              ? null
              : 0;
        }),
      ],
      options(c),
    );
  }
  return {
    update,
    dispose: () => {
      lifecycleRequest?.abort();
      [...graphs, total].forEach((g) => g.dispose());
    },
  };
}
