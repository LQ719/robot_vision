import { pairStages, uncoveredMs } from "../core/pairing.js";
import { S } from "../core/store.js";
import { el, panel, note, kv, raw, button, drawer, metricHelp } from "./ui.js";
import { clock, fmt, valid, exceeds } from "../core/metrics.js";
import { table } from "./tables.js";
const stageKey = (s) =>
  (["fusion", "preview"].includes(s.pipeline) ? "vision" : s.pipeline) +
  "." +
  s.stage +
  "_ms";
const label = (s) => S.registry.metrics[stageKey(s)]?.name_zh || s.stage;
const duration = (s) => s.duration_ns / 1e6;
const stamp = (t) => fmt(t, 4);
function details(s, owner) {
  drawer(label(s) + " · 阶段详情", (root) => {
    const box = panel(
      root,
      "单调时钟 · 同设备实例",
      12,
      s.device_id + " · 线程 " + s.thread_id,
    );
    kv(box)([
      ["起点偏移", stamp(s.offset_ms) + " ms"],
      ["终点偏移", stamp(s.finish_ms) + " ms"],
      ["持续时间", stamp(duration(s)) + " ms"],
      [
        "父阶段",
        owner ? label(owner) : s.parent_span_id ? "链路不完整" : "根阶段",
      ],
      ["阶段标识", s.span_id],
      ["进程实例", s.process_instance_id],
      ["序号", s.sequence],
      ["状态", s.status === "ok" ? "完成" : "异常"],
    ]);
    for (const [k, v] of Object.entries(s.attributes)) {
      const key = stageKey(s).split(".")[0] + "." + k,
        meta = S.registry.metrics[key];
      if (!meta) continue;
      const line = el(
        "p",
        "note",
        meta.name_zh +
          "　" +
          (valid(v) ? fmt(v, 5) + " " + meta.unit : "暂无有效样本"),
      );
      line.append(
        metricHelp(key, () => ({ window: "当前阶段", n: valid(v) ? 1 : 0 })),
      );
      box.append(line);
    }
    raw(box, "原始阶段记录", () => s);
  });
}
function compare(root, spans, reference, g, d, p) {
  const box = panel(
    root,
    "正常帧与异常帧对比",
    12,
    "同组 P50 参考与所选任务 · 单位 ms",
  );
  const aligned = (rows) =>
    rows.filter(
      (s) =>
        s.process_instance_id === g.process &&
        s.device_id === S.device &&
        s.agent_instance === S.instance &&
        s.pipeline === g.pipeline,
    );
  const current = aligned(spans),
    base = aligned(reference?.spans || []);
  if (
    !base.length ||
    !current.length ||
    !reference?.complete ||
    !current.some((s) => s.span_id === p.span)
  ) {
    note(box, "暂无有效样本 · 需要同组、不同且完整的参考链路。");
    return;
  }
  const stat = g.stats[d.metric],
    budget = stat.budget_ms;
  const normal = valid(budget)
    ? !exceeds(d.metric, d.normal.v, budget)
      ? "预算内"
      : "同样超限"
    : "未配置预算";
  note(
    box,
    "参考序号 " +
      d.normal.seq +
      "（" +
      normal +
      "） · 所选序号 " +
      p.seq +
      "（" +
      (valid(budget)
        ? exceeds(d.metric, p.v, budget)
          ? "超限"
          : "预算内"
        : p.v >= stat.percentiles[95]
          ? "分布尾部"
          : "已选择") +
      "）。参考帧不代表已验证正常。按父阶段和串行调用顺序配对。并发或缺失时显示证据不足。",
  );
  const pairs = pairStages(current, base);
  const seen = new Map();
  table(box, ["阶段", "参考耗时", "所选耗时", "变化量", "变化比例"], {
    key: (r) => r[0],
    limit: 12,
  })(
    current.map((s) => {
      const i = seen.get(s.stage) || 0;
      seen.set(s.stage, i + 1);
      const other = pairs.get(s.span_id),
        a = other ? duration(other) : null,
        b = duration(s);
      return [
        label(s) + (i ? " #" + (i + 1) : ""),
        other ? stamp(a) : "证据不足",
        stamp(b),
        a == null ? "—" : stamp(b - a),
        a ? fmt((100 * (b - a)) / a, 2) + "%" : "—",
      ];
    }),
  );
}
export function waterfall(root, p, result, reference, d, actions) {
  const g = d.groups.find((x) => x.id === d.group);
  const box = panel(
    root,
    "逐帧 Trace 瀑布图",
    12,
    (result.complete ? "链路完整" : "链路不完整") +
      " · " +
      clock(p.received_ms ?? result.spans[0]?.received_ms),
  );
  box.classList.add("waterfall");
  note(
    box,
    "端到端取根阶段起止差。阶段耗时包含子调用，重叠区间不能相加。缺少完整依赖关系时无法确定独占耗时与关键路径。",
  );
  note(
    box,
    "Trace ID " +
      p.trace +
      " · " +
      result.spans.length +
      " 个阶段 · 点击阶段查看详情",
  );
  if (!result.complete)
    note(box, "链路不完整 · 请核对采样范围、父阶段及丢失计数。");
  if (!result.same_clock && result.spans.length) {
    const estimates = result.spans.filter(
      (s) =>
        s.pipeline === "ros" &&
        s.attributes.delay_method === "Estimated latency · NTP" &&
        valid(s.attributes.publish_to_receive_ms) &&
        valid(s.attributes.error_ms),
    );
    if (!estimates.length)
      note(box, "跨设备时延不可用 · 各设备单调时钟分别从零绘制。");
    for (const s of estimates.slice(0, 16)) {
      const estimate = note(
        box,
        s.device_id +
          " · 发布至回调估计 " +
          stamp(s.attributes.publish_to_receive_ms) +
          " ms · NTP 误差估计 " +
          stamp(s.attributes.error_ms) +
          " ms。各端单调时钟分别从零绘制。",
      );
      estimate.append(
        metricHelp("ros.publish_to_receive_ms", () => ({
          n: 1,
          window: "当前消息",
        })),
      );
    }
  }
  const byId = new Map(result.spans.map((s) => [s.span_id, s]));
  const lanes = new Map();
  for (const s of result.spans) {
    const key = JSON.stringify([s.device_id, s.agent_instance]);
    if (!lanes.has(key)) lanes.set(key, []);
    lanes.get(key).push(s);
  }
  for (const spans of lanes.values()) {
    const edge = Math.max(...spans.map((x) => x.finish_ms)) || 1;
    const heading = el("div", "span-line span-caption");
    heading.append(
      ...[
        spans[0].device_id + " · 阶段",
        "线程",
        "相对起点 0 至 " + stamp(edge) + " ms",
        "开始 ms",
        "结束 ms",
        "耗时 ms",
      ].map((t) => el("span", "", t)),
    );
    box.append(heading);
    for (const s of spans.slice(0, 160)) {
      const owner = byId.get(s.parent_span_id);
      const k = stageKey(s),
        value = duration(s),
        budget = g.stats[k]?.budget_ms;
      const alert = s.status !== "ok" || exceeds(k, value, budget);
      const row = el("div", "span-line" + (alert ? " exceeded" : ""));
      const head = el("span");
      head.append(
        button(
          (s.parent_span_id ? "↳ " : "") + label(s),
          () => details(s, owner),
          "link",
        ),
        metricHelp(k, () => ({ n: 1, budget, window: "当前链路" })),
      );
      const rail = button("", () => details(s, owner), "span-rail");
      rail.setAttribute("aria-label", label(s) + " 阶段详情");
      const bar = el(
        "i",
        s.stage.includes("wait") ? "wait" : s.parent_span_id ? "child" : "root",
      );
      bar.style.left = (100 * s.offset_ms) / edge + "%";
      bar.style.width = (100 * value) / edge + "%";
      rail.append(bar);
      rail.title =
        label(s) +
        " · " +
        stamp(value) +
        " ms" +
        (owner ? " · 父阶段 " + label(owner) : "");
      row.dataset.span = s.span_id;
      row.dataset.duration = value;
      row.append(
        head,
        el("span", "", s.thread_id),
        rail,
        ...[s.offset_ms, s.finish_ms, value].map((t) =>
          el("span", "", stamp(t)),
        ),
      );
      box.append(row);
    }
    if (spans.length > 160)
      note(box, "仅绘制前 160 个阶段，可查询完整链路接口。");
  }
  if (result.spans.length) {
    const leaves = result.spans
      .filter(
        (x) =>
          x.parent_span_id &&
          !result.spans.some((y) => y.parent_span_id === x.span_id),
      )
      .sort((a, b) => duration(b) - duration(a));
    if (leaves.length)
      note(
        box,
        "主要耗时阶段　" +
          leaves
            .slice(0, 3)
            .map((s) => label(s) + " " + stamp(duration(s)) + " ms")
            .join("　·　") +
          "。按单段持续时间排序，重叠阶段不相加。端到端取根跨度，独占耗时需扣除子段区间并集，关键路径需额外依赖证据。",
      );
    if (result.complete) compare(root, result.spans, reference, g, d, p);
    diagnose(root, p, result, reference, g, actions);
  }
}

function diagnose(root, p, result, reference, g, actions) {
  const box = panel(
    root,
    "瓶颈诊断与优化建议",
    12,
    "仅基于已收到的阶段和同实例快照",
  );
  box.classList.add("diagnosis");
  const target =
    result.spans.find((s) => s.span_id === p.span) ||
    result.spans.find(
      (s) => s.device_id === S.device && s.agent_instance === S.instance,
    );
  if (!target) return;
  const local = (rows) =>
    rows.filter(
      (s) =>
        s.process_instance_id === target.process_instance_id &&
        s.device_id === S.device &&
        s.agent_instance === S.instance,
    );
  const current = local(result.spans),
    base =
      target.process_instance_id === g.process && p.span && reference?.complete
        ? local(reference.spans)
        : [];
  const stages = new Map(current.map((s) => [s.stage, s]));
  const evidence = result.evidence || {};
  const pairs = pairStages(current, base);
  const deltas = current
    .filter((s) => s.parent_span_id || current.length === 1)
    .map((s) => {
      const prev = pairs.get(s.span_id);
      return {
        s,
        v: duration(s),
        diff: prev ? duration(s) - duration(prev) : null,
      };
    });
  const highest =
    deltas
      .filter((x) => valid(x.diff) && x.diff > 0)
      .sort((a, b) => b.diff - a.diff)[0] ||
    deltas.sort((a, b) => b.v - a.v)[0];
  const facts = [
    label(target) +
      " " +
      stamp(duration(target)) +
      " ms，线程 " +
      target.thread_id,
  ];
  if (base.length && deltas.some((x) => x.diff == null))
    facts.push("重复、并发或缺失阶段配对证据不足，未计算相应差值");
  if (highest) {
    const siblings = current.filter((x) => x.stage === highest.s.stage);
    facts.push(
      label(highest.s) +
        (siblings.length > 1 ? " #" + (siblings.indexOf(highest.s) + 1) : "") +
        " " +
        stamp(highest.v) +
        " ms" +
        (valid(highest.diff)
          ? "，相对参考变化 " + stamp(highest.diff) + " ms"
          : ""),
    );
    if (siblings.length > 1) {
      const longest = siblings.reduce((x, y) =>
        duration(y) > duration(x) ? y : x,
      );
      const other = pairs.get(longest.span_id);
      if (other && longest !== highest.s)
        facts.push(
          label(longest) +
            " #" +
            (siblings.indexOf(longest) + 1) +
            " 同名最长阶段，相对参考变化 " +
            stamp(duration(longest) - duration(other)) +
            " ms",
        );
    }
  }
  if (stages.has("inference") && highest?.s.stage === "queue_wait") {
    const prev = pairs.get(stages.get("inference").span_id);
    if (prev)
      facts.push(
        "推理调用变化 " +
          stamp(duration(stages.get("inference")) - duration(prev)) +
          " ms",
      );
  }
  const q = stages.get("local_e2e")?.attributes;
  if (q)
    facts.push(
      "图像队列长度 " + fmt(q.queue_length) + "，累计覆盖 " + fmt(q.overwrites),
    );
  const ev = evidence;
  if (valid(ev.offset_ms))
    facts.push(
      "最近快照相对阶段起点 " +
        fmt(ev.offset_ms, 2) +
        " ms，CPU " +
        fmt(ev.cpu) +
        "%，NPU " +
        fmt(ev.npu) +
        "%，网络收 / 发 " +
        fmt(ev.rx) +
        " / " +
        fmt(ev.tx) +
        " B/s",
    );
  else facts.push("一个采样周期内暂无有效资源快照");
  if (ev.thread)
    facts.push(
      "同号线程快照 PID " +
        ev.thread.pid +
        "，线程 CPU " +
        fmt(ev.thread.cpu) +
        "%，累计调度等待 " +
        (valid(ev.thread.wait_ns)
          ? fmt(ev.thread.wait_ns / 1e6, 3) + " ms"
          : "不可用"),
    );
  let unexplained = false;
  if (result.complete && target.stage === "local_e2e") {
    const gap = uncoveredMs(target, current);
    const baseline = uncoveredMs(pairs.get(target.span_id), base);
    if (valid(gap)) {
      facts.push(
        "根段内直接子阶段未覆盖 " +
          stamp(gap) +
          " ms" +
          (valid(baseline) ? "，参考帧 " + stamp(baseline) + " ms" : "") +
          "。该区间不能归因于任一已测阶段",
      );
      unexplained =
        valid(baseline) && gap - baseline > Math.max(0, highest?.diff ?? 0);
    }
  }
  let suspect = "暂不能确定主要瓶颈",
    advice = "补采完整链路，在相同业务负载下复测。";
  const a = target.attributes;
  if (result.complete) {
    const stage = highest?.s.stage || target.stage;
    if (a.sensor_stale) {
      suspect = "传感器数据过期";
      advice = "核查传感器采样、时间戳和订阅队列。";
    } else if (unexplained) {
      suspect = "未覆盖区间的增量大于任一已配对子阶段的增量，主要原因尚不明确";
      advice = "优先补采未覆盖区间的业务阶段和线程调度记录，核对阻塞与抢占。";
    } else if (stage === "lock_wait" || a.lock_busy) {
      suspect = "锁竞争";
      advice = "核对持锁区间与规划工作线程重叠，检查临界区耗时。";
    } else if (stage === "queue_wait") {
      suspect = "图像队列等待";
      advice =
        "优先检查图像队列和工作线程，核对输入频率、限速、覆盖计数及线程调度。不能据此判定 NPU 性能不足。";
    } else if (target.pipeline === "ros" || stage.includes("publish")) {
      suspect = "通信或回调排队";
      advice = "对照发布、回调、QoS 和端点时钟，排查网络和执行器积压。";
    } else if (target.pipeline === "control" && a.jitter_ms > 0) {
      suspect = "调度竞争或回调推迟";
      advice = "核对计划释放时间、锁和运行队列增量，隔离复测规划负载。";
    } else if (highest) {
      suspect = "计算阶段耗时";
      advice =
        "按相同模型、输入或地图规模复测" +
        label(highest.s) +
        "，分开比较调用、拷贝和线程等待。";
    }
  }
  const part = (name, body) => {
    const row = el("div", "finding");
    row.append(el("strong", "", name), el("span", "", body));
    box.append(row);
  };
  part("已观测事实", facts.join("。") + "。");
  part("疑似原因", suspect + "。采样关联和单次对照不足以证明因果。");
  part("已验证根因", "暂无可复现的受控验证证据。");
  part("建议检查", advice);
  const tools = el("div", "profile-actions"),
    at = ev.received_ms ?? p.received_ms ?? result.spans[0]?.received_ms;
  tools.append(
    button("查看故障黑匣子", () => {
      if (ev.incident) S.openIncident = ev.incident;
      actions.jump(at, S.device, S.instance, "incidents");
    }),
    button("前往实验对比", () => actions.navigate("experiments")),
    button("查看进程与线程", () =>
      actions.jump(at, S.device, S.instance, "process"),
    ),
  );
  if (!ev.incident)
    tools.append(
      el(
        "span",
        "meta",
        S.status.public_archive
          ? "公开归档未提供故障窗口，无法判断有无关联故障"
          : "当前时刻未命中已保存的故障窗口",
      ),
    );
  box.append(tools);
}
