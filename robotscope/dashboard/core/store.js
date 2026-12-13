import { effectiveData } from "./quality.js";
import { instanceKey, interval } from "./metrics.js";

export const S = {
  tab: "overview",
  mode: "live",
  session: "",
  device: "",
  instance: "",
  fleet: false,
  devices: [],
  sessions: [],
  status: {},
  connection: "连接中",
  syncWall: 0,
  syncPerf: 0,
  paused: false,
  range: 300000,
  from: null,
  to: null,
  timeline: null,
  at: null,
  anchor: null,
  playing: false,
  speed: 1,
  version: 0,
  liveByInstance: new Map(),
  historyRows: [],
  moreBefore: false,
  moreAfter: false,
  fleetRows: [],
  events: [],
  incidents: [],
  artifacts: [],
  trend: null,
  pid: "",
  level: "",
  collection: null,
  loading: false,
  stalePeriods: 3,
  requestFailed: false,
  streamFailed: false,
  error: "",
};
export const nowServer = () => S.syncWall + performance.now() - S.syncPerf;
export const scope = () => ({
  session: S.session,
  device: S.device,
  instance: S.instance,
});
export function within() {
  if (S.mode === "live") {
    const end = S.paused ? S.at : Math.round(nowServer());
    return { from: Math.round(end - S.range), to: Math.round(end) };
  }
  return { from: S.from, to: S.to };
}
const MAX_RAW = 8 * 1024 * 1024,
  MAX_INSTANCES = 32;
const compare = (a, b) => a.received_ms - b.received_ms || a.id - b.id;
export function ingest(r, bytes) {
  if (!r || r.session !== S.session || !r.device || !r.instance) return false;
  const k = instanceKey(r.device, r.instance);
  let b = S.liveByInstance.get(k);
  if (!b) {
    if (S.liveByInstance.size >= MAX_INSTANCES) {
      const key = [...S.liveByInstance.keys()].find(
        (v) => v !== instanceKey(S.device, S.instance),
      );
      S.liveByInstance.delete(key);
    }
    b = {
      rows: [],
      ids: new Set(),
      seqs: new Set(),
      sizes: new Map(),
      bytes: 0,
      tail: null,
    };
    S.liveByInstance.set(k, b);
  }
  if (b.ids.has(r.id)) return false;
  if (
    r.kind === "sample" &&
    r.events?.some((e) =>
      ["sequence_duplicate", "sequence_out_of_order"].includes(e.type),
    )
  )
    return false;
  if (!b.tail || compare(b.tail, r) < 0) b.tail = r;
  if (r.kind !== "sample" || (r.seq != null && b.seqs.has(r.seq))) return false;
  b.rows.push(r);
  b.rows.sort(compare);
  b.ids.add(r.id);
  if (r.seq != null) b.seqs.add(r.seq);
  const size = bytes || JSON.stringify(r).length;
  b.sizes.set(r.id, size);
  b.bytes += size;
  while (b.rows.length > 600 || (b.rows.length > 1 && b.bytes > MAX_RAW)) {
    const old = b.rows.shift();
    b.ids.delete(old.id);
    b.seqs.delete(old.seq);
    b.bytes -= b.sizes.get(old.id);
    b.sizes.delete(old.id);
  }
  // Bound aggregate payloads too. Prefer the active instance and retain other instances' tail metadata.
  let total = 0;
  for (const buf of S.liveByInstance.values()) total += buf.bytes;
  if (total > 3 * MAX_RAW)
    for (const [key, buf] of S.liveByInstance) {
      if (key === instanceKey(S.device, S.instance) || buf === b) continue;
      total -= buf.bytes;
      S.liveByInstance.delete(key);
      if (total <= 3 * MAX_RAW) break;
    }
  return true;
}
export function context() {
  const live = S.mode === "live",
    b = S.liveByInstance.get(instanceKey(S.device, S.instance));
  const bounds = within(),
    all = S.fleet
      ? []
      : live
        ? S.paused && S.frozenRows
          ? S.frozenRows
          : b?.rows || []
        : S.historyRows;
  const time = live && !S.paused ? nowServer() : S.at;
  const seen = all.filter(
    (r) =>
      r.received_ms <= time &&
      (!S.anchor || r.received_ms !== time || r.id <= S.anchor),
  );
  const last = seen.at(-1);
  const rows = seen.filter(
    (r) => bounds.from == null || r.received_ms >= bounds.from,
  );
  const age = last ? time - last.received_ms : null;
  const tail = S.paused ? S.frozenTail : b?.tail;
  const disconnected = live && ["disconnected", "stopped"].includes(tail?.kind);
  const failed = live && !S.paused && (S.requestFailed || S.streamFailed);
  const stale =
    !!last &&
    (disconnected ||
      failed ||
      age < 0 ||
      age > S.stalePeriods * interval(last));
  const data = stale ? {} : effectiveData(last?.data, age ?? 0);
  return {
    last,
    rows,
    all,
    time,
    bounds,
    age,
    live,
    tail,
    stale,
    quality: failed
      ? "request_failed"
      : stale
        ? "stale"
        : last
          ? "valid"
          : "missing",
    events: S.events.filter(
      (e) => e.at_ms <= time && (!bounds.from || e.at_ms >= bounds.from),
    ),
    incidents: S.incidents.filter((i) => i.at_ms <= time),
    data,
  };
}
