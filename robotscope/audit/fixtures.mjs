// Counterexamples only. Import the exact adapter in an isolated Node process.
import fs from "node:fs";
const mod = async (f) =>
  import(
    "data:text/javascript;base64," + fs.readFileSync(f).toString("base64")
  );
globalThis.window = { addEventListener() {} };
const archive = (globalThis.robotScopeArchive = {
  profile: { chains: {}, model: { resources: [], groups: [] }, series: {} },
  metrics: { metrics: {} },
});
const { api } = await mod("showcase/replay.js");
const { exceeds } = await mod("dashboard/core/metrics.js");
const out = { fixture: true };
for (const [mid, vs, budget] of [
  ["control.jitter_ms", [-9, 1, 2, 0], 5],
  ["vision.local_e2e_ms", [1, 9, 1, 9], 5],
]) {
  const id = "fixture",
    pipeline = mid.split(".")[0],
    rate = pipeline + ".deadline_miss_rate";
  archive.metrics.metrics[mid] = { unit: "ms" };
  const points = vs.map((v, i) => ({ v, t: i + 1, seq: i + 1 }));
  const derived =
    points.filter((p) => exceeds(mid, p.v, budget)).length / points.length;
  archive.profile.model.groups = [
    {
      id,
      pipeline,
      primary: mid,
      stats: {
        [mid]: {
          budget_ms: budget,
          percentiles: { 50: 1, 95: 9 },
          n: vs.length,
          deadline_miss_rate: derived,
        },
      },
      rates: pipeline === "vision" ? { [rate]: derived } : {},
    },
  ];
  archive.profile.series[id] = { [mid]: points };
  const zoom = await api("profile", {
    from: 1,
    to: pipeline === "vision" ? 1 : 3,
  });
  const g = zoom.groups[0];
  out[mid] = {
    vs,
    budget,
    window: zoom.window,
    ui_expected_ratio:
      zoom.points.filter((p) => exceeds(mid, p.v, budget)).length /
      zoom.points.length,
    replay_stats: g.stats[mid].deadline_miss_rate,
    replay_group_rate: g.rates[rate],
    tail: zoom.tail.map((p) => p.v),
  };
}
console.log(JSON.stringify(out, null, 2));
