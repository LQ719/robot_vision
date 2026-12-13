import assert from "node:assert/strict";
import { pairStages, uncoveredMs } from "../../dashboard/core/pairing.js";
import { effectiveData, npuValue } from "../../dashboard/core/quality.js";
import { interfaceRate } from "../../dashboard/core/metrics.js";
import { S, context, ingest } from "../../dashboard/core/store.js";
const span = (trace, id, parent, start, thread = 1, end = start + 1) => ({
  trace_id: trace,
  span_id: id,
  parent_span_id: parent,
  thread_id: thread,
  start_ns: start,
  end_ns: end,
  stage: parent ? "lock_wait" : "execution",
  device_id: "d",
  agent_instance: "a",
  pipeline: "control",
  process_instance_id: "p",
});
const seq = (t) => [
  span(t, t, null, 0, 1, 20),
  span(t, t + 1, t, 2),
  span(t, t + 2, t, 5),
  span(t, t + 3, t + 2, 6),
];
let ref = seq("r"),
  cur = seq("c").reverse();
assert.equal(pairStages(cur, ref).get("c2").span_id, "r2");
assert.equal(pairStages(cur, ref).get("c3").span_id, "r3");
for (const modify of [
  (a) => a[2].thread_id++,
  (a) => (a[1].end_ns = 6),
  (a) => a.splice(2, 1),
  (a) => (a[1].process_instance_id = "p2"),
  (a) => (a[1].span_id = a[2].span_id),
  (a) => (a[1].trace_id = "other"),
  (a) => (a[1].thread_id = null),
]) {
  const a = seq("r");
  modify(a);
  assert(!pairStages(cur, a).has("c2"));
}
console.log(
  "A10 PASS nested, reordered, overlap, missing, wrong process, duplicate ID, mixed trace, concurrent and missing thread",
);
const net = [
  { name: "lo", rx_Bps: 1, tx_Bps: 3 },
  { name: "eth0", rx_Bps: 0, tx_Bps: 5 },
];
assert.equal(interfaceRate(net, "rx"), 0);
assert.equal(interfaceRate(net.slice(0, 1), "rx"), null);
assert.equal(interfaceRate(net, "tx", "all"), 8);
assert.equal(interfaceRate(net, "rx", "lo"), 1);
assert.equal(interfaceRate(net, "rx", "missing"), null);
assert.equal(interfaceRate([...net, { name: "eth1" }], "tx"), null);
const data = {
  agent: { interval_ms: 100 },
  hardware: { temperatures: [{ celsius: 40 }], age_ms: 0, interval_ms: 200 },
  network: { interfaces: net },
  ros: {
    available: true,
    timeout_s: 1,
    rates: { "/odom": { age_s: 0.95 }, "/scan": { age_s: 0.3 } },
    values: { "/odom": { x: 1 }, "/scan": { n: 10 } },
  },
};
const row = (id, device, instance, received_ms, session = "s") => ({
  id,
  device,
  instance,
  seq: id,
  received_ms,
  kind: "sample",
  session,
  data,
});
const setTime = (x) => {
  S.syncWall = x;
  S.syncPerf = performance.now();
};
Object.assign(S, { session: "s", device: "d", instance: "i", stalePeriods: 4 });
assert(!ingest(row(1, "d", "i", 3000, "wrong")));
assert(ingest(row(2, "d", "i", 2000)));
assert(ingest(row(1, "d", "i", 1900)));
assert(!ingest(row(1, "d", "i", 1900)));
setTime(2090);
let c = context();
assert.equal(c.last.id, 2);
assert(!c.data.ros.values["/odom"]);
assert(c.data.ros.values["/scan"]);
assert(data.ros.values["/odom"]);
setTime(2390);
assert(!context().stale);
setTime(2410);
assert(context().stale);
assert.deepEqual(context().data, {});
assert.equal(effectiveData(data, 1100).hardware.npu.quality, "stale");
setTime(2100);
for (const key of ["requestFailed", "streamFailed"]) {
  S[key] = true;
  assert.equal(context().quality, "request_failed");
  assert.deepEqual(context().data, {});
  S[key] = false;
  assert(context().data.hardware);
}
ingest({ ...row(3, "d", "i", 2090), kind: "disconnected" });
assert(context().stale);
assert(ingest(row(4, "d", "i", 2099)));
assert(!context().stale);
S.device = "d2";
assert(!context().last);
S.device = "d";
S.instance = "i2";
assert(!context().last);
ingest(row(5, "d", "i2", 2000));
assert.equal(context().last.seq, 5);
S.mode = "history";
S.historyRows = [row(6, "d", "i2", 2000)];
S.at = 2010;
setTime(9000);
S.streamFailed = true;
assert(!context().stale);
assert.equal(context().last.seq, 6);
assert(context().data.ros.values["/odom"]);
assert.equal(npuValue({ load_pct: 100 }), null);
console.log(
  "A07 A08 A22 PASS age, hardware, live errors, disconnect, recovery, history, device/session/instance and out-of-order samples",
);
const run = span("t", "p", null, 0, 1, 100);
const work = [
  span("t", "a", "p", 5, 1, 40),
  span("t", "b", "p", 20, 2, 50),
  span("t", "c", "p", 90, 1, 110),
  span("other", "a", "p", 0, 1, 100),
];
assert.equal(uncoveredMs(run, work), 45 / 1e6);
assert.equal(uncoveredMs(run, []), null);
console.log(
  "PASS clipped overlapping child intervals without summing double-counted work",
);
