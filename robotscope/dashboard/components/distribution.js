import { api } from "../core/api.js";
import { S, within } from "../core/store.js";
import { el, panel, select, button, field, note, set } from "./ui.js";
import { table } from "./tables.js";
import { fmt, ts } from "../core/metrics.js";
import { chart } from "../pages/experiments.js";
import { saveJson } from "../pages/missions.js";
export function distributionPanel(root) {
  const p = panel(
      root,
      "实例分布与 A/B 趋势",
      12,
      "完整匹配范围 · 延迟样本分位数和连续单调时间加权",
    ),
    bar = el("div", "actions");
  const choices = S.sessions.map((s) => [s.id, s.id.slice(0, 12)]),
    refs = [],
    requests = [],
    slots = [];
  let compute,
    dead = false;
  function reset() {
    compute?.abort();
    drawings.replaceChildren();
    stats([]);
    set(msg, "选择比较条件后计算。");
  }
  for (const label of ["A", "B"]) {
    const sid = select("分布会话 " + label, [["", "未选择"], ...choices], () =>
        sources(),
      ),
      dev = select("分布实例 " + label, [], reset);
    const idx = refs.length;
    const workload = el("input");
    workload.placeholder = "可选工况与阶段";
    workload.setAttribute("aria-label", "工况与阶段 " + label);
    workload.oninput = reset;
    refs.push({ sid, dev, workload });
    bar.append(
      field("会话 " + label, sid),
      field("实例 " + label, dev),
      field("工况 " + label, workload),
    );
    async function sources() {
      reset();
      requests[idx]?.abort();
      dev.replaceChildren();
      if (!sid.value) return;
      const ctl = new AbortController();
      requests[idx] = ctl;
      try {
        const ds = await api("devices", { session: sid.value }, ctl.signal);
        if (ctl.signal.aborted || dead) return;
        dev.replaceChildren(
          ...ds.map(
            (x) =>
              new Option(
                x.device + " / " + x.instance.slice(0, 10),
                JSON.stringify([x.device, x.instance]),
              ),
          ),
        );
      } catch (e) {
        if (!ctl.signal.aborted) set(msg, e.message);
      }
    }
    slots.push(sources);
  }
  const measures = [
    ["cpu", "系统 CPU %"],
    ["mem", "系统内存 %"],
    ["rtt", "Agent RTT ms"],
    ["npu", "NPU %"],
    ["/robot_vision/results inference_ms", "视觉推理 ms"],
    ["/vision/performance inference_ms", "巡检推理 ms"],
    ["/robot_vision/results detection_fps", "视觉输出 FPS"],
    ["/robot_vision/results local_arrival_to_result_ms", "视觉本机响应 ms"],
  ];
  const metric = select("分布指标", measures, reset),
    range = select(
      "分布范围",
      [
        ["full", "完整会话"],
        ["range", "当前绝对时间范围"],
      ],
      reset,
    );
  bar.append(
    field("指标", metric),
    field("统计范围", range),
    button("计算分布与差值", analyze),
  );
  p.append(bar);
  const msg = note(p, ""),
    stats = table(
      p,
      [
        "实例",
        "有效 / 缺失",
        "最小 / 最大",
        "样本均值",
        "时间加权均值",
        "标准差",
        "P50 / P95 / P99",
        "接收范围",
      ],
      { limit: 4 },
    ),
    drawings = el("div");
  p.append(drawings);
  async function analyze() {
    reset();
    const ctl = new AbortController();
    compute = ctl;
    set(msg, "正在读取选定实例的归档…");
    try {
      const rows = [];
      for (const [i, { sid, dev, workload }] of refs.entries()) {
        if (!sid.value || !dev.value) continue;
        const [device, instance] = JSON.parse(dev.value);
        const d = await api(
          "distribution",
          {
            session: sid.value,
            device,
            instance,
            metric: metric.value,
            ...(range.value === "range" ? within() : {}),
          },
          ctl.signal,
        );
        if (ctl.signal.aborted || dead) return;
        rows.push({
          session: sid.value,
          device,
          instance,
          workload: workload.value.trim(),
          name:
            (i ? "B" : "A") + " · " + device + " / " + instance.slice(0, 10),
          d,
        });
      }
      if (!rows.length) {
        set(msg, "请选择至少一个有数据的设备实例。");
        return;
      }
      stats(
        rows.map(({ name, d }) => [
          name,
          d.n + " / " + d.missing,
          fmt(d.min) + " / " + fmt(d.max),
          fmt(d.mean),
          fmt(d.time_mean),
          fmt(d.stddev),
          [50, 95, 99].map((p) => fmt(d.percentiles[p])).join(" / "),
          ts(d.first) + " – " + ts(d.last),
        ]),
      );
      let text =
        "分位数为有效遥测样本的最近秩。时间加权均值按连续样本左端值积分，跳过断档。";
      if (
        rows.length === 2 &&
        (!rows[0].workload || rows[0].workload !== rows[1].workload)
      )
        text += " 两次工况与任务阶段尚未匹配，数值并列展示。";
      else if (rows.length === 2) {
        const a = rows[0].d.mean,
          b = rows[1].d.mean;
        text +=
          " 均值 B−A " +
          (Number.isFinite(a) && Number.isFinite(b) ? fmt(b - a) : "—") +
          "，相对变化 " +
          (Number.isFinite(b) && Number.isFinite(a) && a !== 0
            ? fmt(((b - a) * 100) / a) + "%"
            : "—") +
          " · 按填写的共同工况 " +
          rows[0].workload;
      }
      set(msg, text);
      drawings.append(
        button("导出本次统计", () =>
          saveJson("robotscope-distribution.json", {
            metric: metric.value,
            method: text,
            generated_utc: new Date().toISOString(),
            rows,
          }),
        ),
      );
      chart(
        drawings,
        rows.map((x) => ({ name: x.name, data: x.d.trend })),
        "各自接收时间范围 0–100% · 每桶实测最大值",
      );
      for (const { name, d } of rows)
        if (d.n)
          chart(
            drawings,
            [{ name: name + " · 区间样本数", data: d.bins }],
            "16 个等宽数值区间 · " + fmt(d.min) + " 至 " + fmt(d.max),
            true,
          );
    } catch (e) {
      if (!ctl.signal.aborted) set(msg, e.message);
    }
  }
  refs[0].sid.value = S.session || "";
  slots[0]();
  return () => {
    dead = true;
    requests.forEach((r) => r?.abort());
    compute?.abort();
  };
}
