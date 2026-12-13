// Read-only adapter for the reviewed, single-device archive. No HTTP fallbacks.
const D = globalThis.robotScopeArchive;
const inRange = (t, q) => t >= (q.from ?? -Infinity) && t <= (q.to ?? Infinity);
const samples = (q) => D.samples.filter((r) => inRange(r.received_ms, q));
const number = Number.isFinite;
const urls = new Map();

export function publicAsset(endpoint, q) {
  const key =
    endpoint === "experiment-asset"
      ? q.id + "/" + q.file
      : q.kind === "photo"
        ? "photo/" + q.object
        : q.kind;
  if (!urls.has(key)) {
    const [, mime, bytes] = D.assets[key];
    const data = Uint8Array.from(atob(bytes), (c) => c.charCodeAt(0));
    urls.set(key, URL.createObjectURL(new Blob([data], { type: mime })));
  }
  return urls.get(key);
}
window.addEventListener("pagehide", (e) => {
  if (e.persisted) return;
  for (const uri of urls.values()) URL.revokeObjectURL(uri);
  urls.clear();
});
export const experimentCatalog = async () => D.experiments;

function timeline(rows, q) {
  const full = D.timeline;
  if (q.from == null && q.to == null) return full;
  const first = rows[0]?.received_ms ?? null,
    last = rows.at(-1)?.received_ms ?? null;
  const bins = Array.from(
    { length: rows.length ? full.bins.length : 0 },
    () => ({ samples: 0, info: 0, warn: 0, error: 0 }),
  );
  if (rows.length) {
    const bin = (t) =>
      bins[
        Math.max(
          0,
          Math.min(
            bins.length - 1,
            Math.floor(((t - first) * bins.length) / (last - first + 1)),
          ),
        )
      ];
    for (const row of rows) bin(row.received_ms).samples++;
    for (const e of D.events.slice().reverse()) {
      if (!inRange(e.at_ms, q)) continue;
      const b = bin(e.at_ms),
        k = e.level === "INFO" ? "info" : e.level === "WARN" ? "warn" : "error";
      b[k]++;
      b[k + "_ms"] ??= e.at_ms;
    }
  }
  const gaps = full.gaps.filter(([a, b]) => inRange(a, q) && inRange(b, q));
  return {
    ...full,
    first,
    last,
    bins,
    gaps,
    gap_count: gaps.length,
    samples: rows.length,
  };
}

function events(q) {
  const asc = q.order === "asc";
  const rows = D.events.filter((e) => {
    if (!inRange(e.at_ms, q)) return false;
    if (
      ["pid", "level", "type"].some(
        (k) => q[k] && String(e[k]) !== String(q[k]),
      )
    )
      return false;
    if (
      q.text &&
      ![e.type, e.detail].some((v) =>
        v?.toLowerCase().includes(q.text.toLowerCase()),
      )
    )
      return false;
    if (q.cursor_id != null) {
      const diff =
        e.at_ms - q.cursor_ms ||
        e.id - q.cursor_id ||
        e.ordinal - q.cursor_ordinal;
      if (asc ? diff <= 0 : diff >= 0) return false;
    }
    return true;
  });
  return (asc ? rows.reverse() : rows).slice(0, q.limit ?? 120);
}

// The original server's full-window statistics are packaged unchanged. Recompute
// only a custom zoom window using its nearest-rank and 16-bin conventions.
function stats(points, base) {
  const values = points
    .map((p) => p.v)
    .filter(number)
    .sort((a, b) => a - b);
  const n = values.length,
    min = values[0] ?? null,
    max = values.at(-1) ?? null;
  const bins = Array(16).fill(0),
    percentiles = {};
  let mean = 0,
    m2 = 0,
    high = 0;
  values.forEach((x, i) => {
    const delta = x - mean;
    mean += delta / (i + 1);
    m2 += delta * (x - mean);
    if (base.budget_ms != null && x > base.budget_ms) high++;
    bins[Math.min(15, Math.floor(((x - min) * 16) / (max - min || 1)))]++;
  });
  if (n)
    for (const p of [50, 90, 95, 99])
      percentiles[p] = values[Math.ceil((n * p) / 100) - 1];
  return {
    ...base,
    min,
    max,
    n,
    mean: n ? mean : null,
    stddev: n ? Math.sqrt(Math.max(0, m2 / n)) : null,
    missing: points.length - n,
    bins,
    percentiles,
    deadline_miss_rate: n && base.budget_ms != null ? high / n : null,
  };
}

// The server only reconstructs a publish-to-callback interval when both
// spans with the same parent are present in the selected time window.
const published = new Map();
for (const { spans } of Object.values(D.profile.chains)) {
  const parents = new Map(
    spans
      .filter((s) => s.pipeline === "vision" && s.stage === "publish")
      .map((s) => [s.parent_span_id, s.received_ms]),
  );
  for (const s of spans)
    if (
      s.pipeline === "ros" &&
      s.stage === "callback" &&
      parents.has(s.parent_span_id)
    )
      published.set(s.span_id, parents.get(s.parent_span_id));
}
function profile(q) {
  const { model, series } = D.profile;
  const resources = model.resources.filter((r) => inRange(r.t, q));
  if (q.context === "monitor") {
    const minutes = D.profile.minutes.filter(
      (r) =>
        (q.to == null || r.minute_ms <= q.to) &&
        (q.from == null || r.minute_ms + 60000 > q.from),
    );
    return { groups: [], resources, sample_limit: false, minutes };
  }
  const all = q.from == null && q.to == null,
    groups = [],
    byId = {};
  let start = Infinity,
    end = -Infinity;
  for (const g of model.groups) {
    const selected = {},
      summary = {};
    for (const [k, values] of Object.entries(series[g.id])) {
      const points = all
        ? values
        : values.filter(
            (p) =>
              inRange(p.t, q) &&
              (k !== "ros.publish_to_receive_ms" ||
                inRange(published.get(p.span), q)),
          );
      if (!points.length) continue;
      const s = (summary[k] = all ? g.stats[k] : stats(points, g.stats[k]));
      if (s.n) {
        selected[k] = points
          .filter((p) => number(p.v))
          .sort((a, b) => a.t - b.t);
        start = Math.min(start, selected[k][0].t);
        end = Math.max(end, selected[k].at(-1).t);
      }
    }
    const primary = selected[g.primary]
      ? g.primary
      : Object.keys(selected).find((k) => k.endsWith("_ms"));
    if (!primary) continue;
    byId[g.id] = selected;
    groups.push({ ...g, primary, stats: summary });
  }
  const result = {
    groups,
    resources,
    window: groups.length ? [start, end] : [],
    detail_every: model.detail_every,
    override: false,
    truncated: false,
    sample_limit: false,
  };
  if (q.context === "resource") {
    result.lanes = model.lanes.filter((p) => inRange(p.t, q));
    const offset = result.lanes[0]?.start ?? 0;
    result.lanes = result.lanes.map((p) => ({
      ...p,
      start: p.start - offset,
      end: p.end - offset,
    }));
  }
  const available = groups.filter(
    (g) => !q.view || q.view.split(",").includes(g.pipeline),
  );
  const group = available.find((g) => g.id === q.group) || available[0];
  if (!group) return result;
  const rows = byId[group.id];
  const metric = Object.hasOwn(rows, q.metric) ? q.metric : group.primary;
  const s = group.stats[metric];
  const points = rows[metric];
  const ranked = points.slice().sort((a, b) => a.v - b.v);
  const normal = ranked.find((p) => p.v === s.percentiles["50"]);
  const tail = ranked
    .filter(
      (p) =>
        p.v >= s.percentiles["95"] ||
        (s.budget_ms != null && p.v > s.budget_ms),
    )
    .sort((a, b) => b.v - a.v)
    .slice(0, 50);
  const lines = {};
  const line = (items) => items.map((p) => [p.t, p.v]);
  for (const [k, values] of Object.entries(rows)) {
    if (
      k !== metric &&
      D.metrics.metrics[k].unit === D.metrics.metrics[metric].unit
    )
      lines[k] = line(values);
  }
  return {
    ...result,
    group: group.id,
    metric,
    points,
    lines,
    normal,
    tail,
    queue: line(rows["vision.queue_length"] || []),
  };
}

function lookup(endpoint, q) {
  switch (endpoint) {
    case "status":
      return {
        mode: "history",
        session: null,
        server_ms: Date.now(),
        version: "3.0",
        db: "vision.sqlite",
        settings: {
          wire_version: 1,
          preview_enabled: false,
          enable_replay: false,
        },
        recording: { enabled: false, running: false },
        storage: null,
      };
    case "collection":
      return D.collection;
    case "metrics":
      return D.metrics;
    case "experiments":
      return D.experiments;
    case "experiment":
      return D.tables[q.id + "/" + q.file];
    case "lab":
      return q.id ? D.runs[q.id] : D.lab;
    case "missions":
      return D.missions;
    case "mission":
      return q.id === D.mission.id ? D.mission : null;
    case "detections": {
      const offset = Number(q.offset) || 0,
        next = offset + Number(q.limit || 12);
      return {
        frames: D.frames.slice(offset, next),
        next_offset: next < D.frames.length ? next : null,
        file: "detections.jsonl",
      };
    }
    case "sessions":
      return q.before_id ? [] : D.sessions;
    case "devices":
      return D.devices;
    case "timeline":
      return timeline(samples(q), q);
    case "window":
      return { records: samples(q), more_before: false, more_after: false };
    case "latest":
      return D.latest.filter((r) => r.last_ms <= (q.to ?? Infinity)).slice(-1);
    case "events":
      return events(q);
    case "artifacts":
    case "incidents":
      return [];
    case "profile":
      return profile(q);
    case "traces": {
      const { chains, evidence } = D.profile;
      const chain = Object.hasOwn(chains, q.trace) && chains[q.trace];
      if (!chain)
        return {
          complete: false,
          cycle: false,
          same_clock: false,
          missing: [],
          spans: [],
        };
      if (!q.evidence) return chain;
      return {
        ...chain,
        evidence: evidence[q.span ?? chain.spans[0]?.span_id] || {},
      };
    }
    case "summary":
    case "lifecycles":
    case "distribution": {
      const rows = samples(q),
        batch = D.ranges[rows[0]?.id + "-" + rows.at(-1)?.id];
      if (endpoint === "summary") return batch?.summary ?? [];
      if (endpoint === "lifecycles")
        return batch?.lifecycles ?? { items: [], truncated: false };
      return (
        batch?.distributions[q.metric] ?? {
          metric: q.metric,
          n: 0,
          missing: 0,
          first: null,
          last: null,
          min: null,
          max: null,
          mean: null,
          stddev: null,
          time_mean: null,
          percentiles: {},
          bins: Array(16).fill(0),
          trend: Array(40).fill(null),
        }
      );
    }
    default:
      throw new Error("此查询需要本地服务，公开回放中不可用。");
  }
}
export async function api(endpoint, params = {}, signal) {
  if (signal?.aborted) throw new DOMException("已取消查询", "AbortError");
  return lookup(endpoint, params);
}
