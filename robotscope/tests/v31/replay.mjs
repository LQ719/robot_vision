// Small deterministic counterexamples only, never bundled with the archive.
import fs from "node:fs";
import assert from "node:assert/strict";
globalThis.window = { addEventListener() {} };
const D = (globalThis.robotScopeArchive = {
  devices: [{ device: "dev", instance: "i", session: "s" }],
  sessions: [{ id: "s" }],
  mission: { id: "m" },
  profile: { chains: {}, model: { resources: [], groups: [] }, series: {} },
  ranges: {},
  samples: [{ id: 1, received_ms: 1 }],
  metrics: { metrics: {} },
});
const { api, stats } = await import("../../showcase/replay.js");
const simple = async (mid, values, q, budget = 5) => {
  const id = "case",
    pipeline = mid.split(".")[0];
  D.metrics.metrics[mid] = { unit: "ms" };
  D.profile.model.groups = [
    {
      id,
      pipeline,
      primary: mid,
      stats: { [mid]: { budget_ms: budget, n: values.length } },
      rates: { [pipeline + ".deadline_miss_rate"]: 0.5 },
    },
  ];
  D.profile.series[id] = {
    [mid]: values.map((v, i) => ({
      v,
      t: i + 1,
      seq: i + 1,
      received_ms: i + 1,
      event_ms: i * 0.1,
      span: "s" + i,
    })),
  };
  return api("profile", q);
};
const failures = [];
async function check(id, fn) {
  try {
    await fn();
    console.log(id, "PASS");
  } catch (e) {
    console.log(id, "FAIL", e.message.slice(0, 160));
    failures.push(id);
  }
}
await check("A05", async () => {
  const d = await simple("control.jitter_ms", [-9, 1, 2], { from: 1, to: 3 });
  assert.equal(d.groups[0].stats[d.metric].deadline_miss_rate, 1 / 3);
  assert.equal(d.tail[0].v, -9);
});
await check("A06", async () => {
  const d = await simple("vision.local_e2e_ms", [1, 9, 1, 9], {
    from: 1,
    to: 1,
  });
  assert.equal(d.groups[0].rates["vision.deadline_miss_rate"], 0);
  assert.equal(d.points.length, 1);
});
await check("A11", async () => {
  for (const k of [
    "device",
    "instance",
    "session",
    "task",
    "task_id",
    "mission_id",
  ]) {
    await assert.rejects(api("window", { [k]: "other" }), /不匹配|未收录/);
  }
  await assert.rejects(api("window", { from: 10, to: 1 }));
  await assert.rejects(api("window", { from: NaN }));
  await assert.rejects(api("detections", { id: "wrong" }));
  assert.equal(
    (await api("window", { device: "dev", instance: "i", session: "s" }))
      .records.length,
    1,
  );
});
await check("A24", async () => {
  let v = await api("distribution", { metric: "cpu", from: 3 });
  assert.equal(v.weight_ms, 0);
  assert.equal(v.time_mean, null);
  assert.equal(v.n, 0);
});
await check("A04", async () => {
  let d = await simple("vision.local_e2e_ms", [1, 9, 1, 9], {
    axis: "event",
    event_from: 0.1,
    event_to: 0.2,
  });
  assert.deepEqual(
    d.points.map((x) => x.t),
    [0.1, 0.2],
  );
});
if (process.argv[2]) {
  const results = [];
  for (const v of JSON.parse(fs.readFileSync(process.argv[2]))) {
    const values = v.values.map((x) =>
      x === "NaN" ? NaN : x === "Inf" ? Infinity : x,
    );
    const d = await simple(
      v.key,
      values,
      { from: 1, to: v.values.length || 1 },
      v.budget,
    );
    results.push({
      stat:
        d.groups[0]?.stats[v.key] ??
        stats(
          values.map((v) => ({ v })),
          { budget_ms: v.budget },
          v.key,
        ),
      points: d.points?.map((x) => x.seq) ?? [],
      tail: d.tail?.map((x) => x.seq) ?? [],
    });
  }
  fs.writeFileSync(process.argv[3], JSON.stringify(results));
}
if (failures.length) process.exitCode = 1;
