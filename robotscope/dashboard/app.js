import { api } from "./core/api.js";
import { S, scope, within, context, nowServer, ingest } from "./core/store.js";
import {
  instanceKey,
  ts,
  clock,
  duration,
  valid,
  fmt,
} from "./core/metrics.js";
import {
  $,
  el,
  button,
  set,
  icon,
  emit,
  panel,
  badge,
} from "./components/ui.js";
import { table } from "./components/tables.js";
import { controller } from "./components/timeline.js";
import { overview } from "./pages/overview.js";
import { processes } from "./pages/process.js";
import { network } from "./pages/network.js";
import { robot } from "./pages/robot.js";
import { events } from "./pages/events.js";
import { history } from "./pages/history.js";
import { incidents } from "./pages/incidents.js";
import { collection } from "./collection.js";

const pages = {
  overview,
  process: processes,
  network,
  robot,
  collection,
  history,
  events,
  incidents,
};
const pending = new Map();
let stream = null,
  view = null,
  viewKey = "",
  frame = 0,
  playTimer = 0,
  supportTimer = 0,
  seekToken = 0;
let workbench = null,
  missions = null;
let booting = true,
  lastEventId = 0,
  eventsSince = 0,
  scopeRequest = 0,
  statusTick = 0,
  updateTimeline;
const errors = new Map();
function problem(key, text) {
  if (text) errors.set(key, text);
  else errors.delete(key);
  set($("notice"), [...errors.values()].join(" · "));
}
async function request(slot, endpoint, params, apply) {
  pending.get(slot)?.abort();
  const controller = new AbortController(),
    version = S.version;
  pending.set(slot, controller);
  try {
    const data = await api(endpoint, params, controller.signal);
    if (version !== S.version || controller.signal.aborted) return false;
    apply(data);
    problem(slot, null);
    return true;
  } catch (err) {
    if (!controller.signal.aborted && version === S.version)
      problem(slot, err.message);
    return false;
  } finally {
    if (pending.get(slot) === controller) pending.delete(slot);
  }
}
function display() {
  const ctx = context();
  const state =
    S.mode === "history" ? "历史回放" : S.paused ? "实时已暂停" : S.connection;
  set($("connection"), state);
  $("connection").className =
    "tag " +
    (S.mode === "history"
      ? "info"
      : S.paused || state.includes("重")
        ? "warn"
        : state === "SSE 已连接"
          ? "good"
          : "muted");
  const w = S.status.storage;
  set($("storage"), w?.state === "DEGRADED" ? "当前存储降级" : "");
  $("storage").className = w?.state === "DEGRADED" ? "tag error" : "";
  const tail = ctx.tail;
  const fresh = !ctx.live
    ? "回放光标 " + clock(S.at)
    : S.fleet
      ? "设备实例总览"
      : S.paused
        ? "观测已冻结"
        : tail?.kind === "stopped"
          ? "Agent 已停止采集"
          : tail?.kind === "disconnected"
            ? "Agent 已断开"
            : !ctx.last
              ? "等待设备采样"
              : ctx.stale
                ? "样本已过期"
                : "最新样本";
  set(
    $("fresh"),
    fresh +
      (ctx.live && ctx.last
        ? " · " +
          clock(ctx.last.received_ms) +
          " · " +
          duration(Math.max(0, ctx.age))
        : ctx.last && !ctx.live && ctx.age > 0
          ? " · 样本距光标 " + duration(ctx.age)
          : ""),
  );
  $("fresh-dot").className =
    "dot " +
    (!ctx.live
      ? "info"
      : ctx.stale || S.paused
        ? "warn"
        : ctx.last && tail?.kind === "sample"
          ? "good"
          : "");
  set(
    $("footer"),
    ctx.last
      ? "明细 " +
          clock(ctx.rows[0]?.received_ms) +
          " – " +
          clock(ctx.rows.at(-1)?.received_ms) +
          "（" +
          ctx.rows.length +
          " 个采样） · 设备 " +
          ctx.last.device +
          " / " +
          ctx.last.instance +
          " · 设备时间 " +
          ts(ctx.last?.data?.wall_ms) +
          " · 服务端接收 " +
          ts(ctx.last.received_ms) +
          " · #" +
          ctx.last.seq
      : S.fleet
        ? "设备实例总览 · " + S.fleetRows.length + " 个已登记实例"
        : "等待所选范围内的采样",
  );
  $("pause").hidden = S.mode !== "live";
  set($("pause"), S.paused ? "恢复实时" : "暂停实时");
  const filter = ["process", "events"].includes(S.tab);
  $("advanced").hidden = !filter;
  $("level-field").hidden = S.tab !== "events";
  updateTimeline?.();
  return ctx;
}
function fleetView(root) {
  const p = panel(root, "设备实例概览", 12, "各实例最近一次观测");
  const list = table(
    p,
    [
      "设备",
      "Agent 实例",
      "最近接收",
      "样本序号",
      "系统 CPU",
      "内存",
      "观测状态",
    ],
    { search: true, key: (r) => r[1] },
  );
  return {
    update: () =>
      list(
        S.fleetRows.map((r) => [
          { text: r.device, action: () => pick(r.device, r.instance) },
          r.instance,
          ts(r.sample_ms),
          r.seq,
          ...[r.cpu, r.mem].map((x) =>
            S.mode === "live" &&
            (S.requestFailed ||
              S.streamFailed ||
              r.kind !== "sample" ||
              nowServer() - r.sample_ms >
                S.stalePeriods * (r.interval_ms || 1000))
              ? "不可用"
              : fmt(x) + " %",
          ),
          badge(
            S.mode === "history"
              ? "历史观测"
              : r.kind === "stopped"
                ? "已停止"
                : r.kind === "disconnected"
                  ? "离线"
                  : r.kind === "sample"
                    ? nowServer() - r.sample_ms >
                      S.stalePeriods * (r.interval_ms || 1000)
                      ? "样本过期"
                      : "已接收样本"
                    : "未收到数据",
            S.mode === "history" ? "info" : "muted",
          ),
        ]),
      ),
  };
}
function render() {
  frame = 0;
  if (document.hidden) return;
  const ctx = display();
  const fleet =
    S.fleet &&
    (["overview", "process", "robot"].includes(S.tab) ||
      (!workbench && S.tab === "network"));
  const empty =
    !S.fleet &&
    ["overview", "process", "network"].includes(S.tab) &&
    !(workbench && S.tab === "network") &&
    !ctx.last &&
    (!S.device || (S.mode === "history" && S.timeline?.samples === 0));
  const key =
    S.tab +
    "/" +
    (empty ? "empty" : fleet ? "fleet" : "single") +
    "/" +
    S.version;
  if (viewKey !== key) {
    view?.dispose?.();
    $("view").replaceChildren();
    delete $("view").dataset.sampleSeq;
    delete $("view").dataset.quality;
    viewKey = key;
    if (empty) {
      const box = panel(
        $("view"),
        S.loading ? "正在读取会话" : "等待设备采样",
        12,
      );
      const message = el(
        "p",
        "note",
        S.mode === "history"
          ? "当前会话或时间范围没有保存的样本。可在历史运行中选择会话。"
          : "服务已启动，等待 Agent 通过配置的 TCP 端口接入。",
      );
      box.append(message);
      view = null;
      return;
    }
    const actions = {
      navigate,
      jump,
      pick,
      enter,
      refresh: queueRender,
      loadSupport: refreshSupport,
    };
    view = (fleet ? fleetView : pages[S.tab])($("view"), actions);
    if (workbench && !fleet)
      view = workbench.decorate($("view"), actions, S.tab, view);
  }
  view?.update?.(ctx);
  // Capture rendered identity atomically with the values, even between SSE and the next frame.
  $("view").dataset.sampleSeq = ctx.last?.seq ?? "";
  $("view").dataset.quality = ctx.quality;
}
function queueRender() {
  if (!frame && !document.hidden) frame = requestAnimationFrame(render);
}
function navigate(tab) {
  if (!Object.hasOwn(pages, tab)) return;
  const parent = workbench?.parentOf(tab) ?? tab;
  const bar = $("sections");
  bar.replaceChildren();
  for (const [id, label] of workbench?.sections[parent] || []) {
    const b = button(label, () => navigate(id));
    b.dataset.tab = id;
    b.setAttribute("aria-pressed", String(tab === id));
    bar.append(b);
  }
  S.tab = tab;
  if (["map", "exploration", "plans", "vision"].includes(tab))
    missions?.open();
  if (workbench && location.hash !== "#" + tab)
    window.history.replaceState(null, "", "#" + tab);
  document.querySelectorAll("nav button[data-tab]").forEach((n) => {
    if (n.dataset.tab === parent) {
      n.setAttribute("aria-current", "page");
      set($("heading"), n.title);
      set($("crumb-page"), n.title);
      let h = n.previousElementSibling;
      while (h && h.tagName !== "H3") h = h.previousElementSibling;
      set($("group"), n.dataset.group || h?.textContent);
      if (n.closest("details")) n.closest("details").open = true;
    } else n.removeAttribute("aria-current");
  });
  document.title =
    $("heading").textContent +
    (workbench ? " · RobotScope V3.1" : " · RobotScope V2");
  problem("action", null);
  queueRender();

  if (tab === "incidents" || tab === "events") supportSoon();
}
function deviceOptions() {
  const sel = $("device"),
    key = S.fleet ? "*" : S.device ? instanceKey(S.device, S.instance) : "";
  const options = [
    ["*", "全部设备 · 实例概览"],
    ...S.devices.map((d) => [
      instanceKey(d.device, d.instance),
      d.device + " / " + d.instance.slice(0, 10),
    ]),
  ];
  if (!key) options.unshift(["", "等待设备"]);
  if (JSON.stringify(options) !== sel.dataset.options) {
    sel.dataset.options = JSON.stringify(options);
    sel.replaceChildren(...options.map(([v, t]) => new Option(t, v)));
  }
  sel.value = key;
  sel.title = S.fleet ? "全部实例" : S.device + " / " + S.instance;
}
function sessionsOptions() {
  if (S.session && !S.sessions.some((s) => s.id === S.session))
    S.sessions.unshift({ id: S.session });
  const n = $("session");
  n.replaceChildren(
    ...S.sessions.map((s) => new Option(s.id.slice(0, 14), s.id)),
  );
  n.value = S.session;
  n.title = S.session;
  n.disabled = S.mode === "live";
}
function ranges() {
  const n = $("range"),
    live = S.mode === "live";
  n.replaceChildren(
    ...(live
      ? [
          [60000, "最近 1 分钟"],
          [300000, "最近 5 分钟"],
          [900000, "最近 15 分钟"],
          [3600000, "最近 1 小时"],
        ]
      : [
          ["full", "完整会话"],
          ["custom", "自定义范围"],
        ]
    ).map(([v, t]) => new Option(t, v)),
  );
  n.value = live ? String(S.range) : S.from == null ? "full" : "custom";
}
function stopPlay() {
  clearTimeout(playTimer);
  S.playing = false;
}
function invalidate() {
  S.version++;
  seekToken++;
  pending.forEach((c) => c.abort());
  pending.clear();
  errors.clear();
  problem("action", null);
  clearTimeout(supportTimer);
  stopPlay();
  S.historyRows = [];
  S.events = [];
  S.incidents = [];
  S.artifacts = [];
  S.timeline = null;
  S.trend = null;
  S.moreBefore = S.moreAfter = false;
  S.anchor = null;
  S.collection = null;
  S.frozenRows = null;
  S.frozenTail = null;
  S.paused = false;
}
function pick(device, instance, fleet = false) {
  invalidate();
  Object.assign(S, { device, instance, fleet });
  deviceOptions();
  queueRender();
  loadScope(S.at);
}
function observeDevice(r) {
  if (
    !S.devices.some((d) => d.device === r.device && d.instance === r.instance)
  ) {
    S.devices.push({
      device: r.device,
      instance: r.instance,
      metadata: r.metadata || r.data?.metadata || {},
    });
    deviceOptions();
  }
  if (!S.device && !S.fleet) {
    S.device = r.device;
    S.instance = r.instance;
    deviceOptions();
    if (!booting) loadScope();
  }
}
function connect() {
  stream?.close();
  stream = null;
  if (S.mode !== "live") return;
  const source = new EventSource(
    "/api/live" + (lastEventId ? "?after=" + lastEventId : ""),
  );
  stream = source;
  source.onopen = () => {
    if (source !== stream) return;
    S.streamFailed = false;
    S.connection = "SSE 已连接";
    queueRender();
  };
  source.onerror = () => {
    if (source !== stream) return;
    S.streamFailed = true;
    S.connection = "SSE 重连中";
    queueRender();
  };
  source.onmessage = (e) => {
    if (source !== stream || S.mode !== "live") return;
    let r;
    try {
      r = JSON.parse(e.data);
    } catch {
      problem("stream", "收到无法解析的遥测记录");
      return;
    }
    if (r.session !== S.session) {
      pollStatus();
      return;
    }
    if (lastEventId && r.id > lastEventId + 1 && !document.hidden)
      supportSoon();
    lastEventId = Math.max(lastEventId, r.id);
    observeDevice(r);
    ingest(r, e.data.length);
    if (S.fleet || (r.device === S.device && r.instance === S.instance)) {
      if (r.events?.length && !S.paused) {
        const additions = r.events.map((v, ordinal) => ({
          ...v,
          ordinal,
          id: r.id,
          at_ms: r.received_ms,
          session: r.session,
          device: r.device,
          instance: r.instance,
        }));
        S.events = mergeEvents(additions, S.events);
        eventsSince++;
      }
      if (!S.paused) queueRender();
    }
  };
}
function mergeEvents(a, b) {
  const map = new Map();
  for (const e of [...a, ...b])
    map.set([e.session, e.id, e.ordinal].join("/"), e);
  return [...map.values()]
    .sort((x, y) => y.at_ms - x.at_ms || y.id - x.id || y.ordinal - x.ordinal)
    .slice(0, 500);
}
function refreshSupport() {
  if (!S.session) return;
  const f = {
    ...scope(),
    ...within(),
    to: S.mode === "history" || S.paused ? S.at : undefined,
  };
  const isLive = S.mode === "live" && !S.paused;
  request("events", "events", { ...f, limit: 200 }, (ev) => {
    S.events = isLive ? mergeEvents(ev, S.events) : ev;
    queueRender();
  });
  request(
    "incidents",
    "incidents",
    { ...f, context: 1, limit: 128 },
    (rows) => {
      S.incidents = rows;
      queueRender();
    },
  );
  if (S.tab === "incidents")
    request("artifacts", "artifacts", f, (rows) => {
      S.artifacts = rows;
      queueRender();
    });
}
function supportSoon() {
  clearTimeout(supportTimer);
  supportTimer = setTimeout(refreshSupport, 130);
}
async function loadWindow(at, anchor) {
  return request(
    "window",
    "window",
    {
      ...scope(),
      ...within(),
      at,
      anchor_id: anchor,
      index_only: S.fleet ? "1" : null,
      limit: 40,
    },
    (v) => {
      S.historyRows = v.records;
      S.moreBefore = v.more_before;
      S.moreAfter = v.more_after;
    },
  );
}
async function loadScope(target = null) {
  const version = S.version,
    requestId = ++scopeRequest;
  if (!S.session) {
    queueRender();
    return;
  }
  if (S.mode === "history") {
    await request("timeline", "timeline", { ...scope(), ...within() }, (tl) => {
      S.timeline = tl;
    });
    if (version !== S.version || requestId !== scopeRequest) return;
    const tl = S.timeline;
    if (tl?.samples) {
      const lo = S.from ?? tl.axis_first ?? tl.first,
        hi = S.to ?? tl.axis_last ?? tl.last;
      await seek(Math.max(lo, Math.min(hi, target ?? tl.last)), null, false);
    } else {
      S.at = target;
      queueRender();
    }
  } else if (S.device) {
    await request(
      "seed",
      "records",
      { ...scope(), ...within(), kind: "sample", limit: 64 },
      (rows) => {
        rows
          .slice()
          .reverse()
          .forEach((r) => ingest(r));
        queueRender();
      },
    );
    if (version !== S.version || requestId !== scopeRequest) return;
    await request("tail", "records", { ...scope(), limit: 1 }, (rows) => {
      rows.forEach((r) => ingest(r));
      queueRender();
    });
    if (version !== S.version || requestId !== scopeRequest) return;
    loadTrend();
  }
  if (version !== S.version || requestId !== scopeRequest) return;
  if (S.fleet) loadFleet();
  refreshSupport();
  queueRender();
}
function loadFleet() {
  if (!S.session) return;
  request(
    "fleet",
    "latest",
    { session: S.session, to: S.mode === "history" || S.paused ? S.at : null },
    (rows) => {
      S.fleetRows = rows;
      queueRender();
    },
  );
}
function loadTrend() {
  if (!S.device || S.mode !== "live" || S.paused) return;
  const f = within();
  request("trends", "trends", { ...scope(), ...f }, (v) => {
    S.trend = v[0] ? { ...v[0], from: f.from, to: f.to } : null;
    queueRender();
  });
}
async function enter(
  mode,
  sid = S.session,
  dev = null,
  inst = null,
  target = null,
) {
  invalidate();
  stream?.close();
  stream = null;
  lastEventId = 0;
  S.liveByInstance.clear();
  Object.assign(S, {
    mode,
    session: mode === "live" ? S.status.session : sid,
    from: null,
    to: null,
    at: null,
    device: dev ?? "",
    instance: inst ?? "",
    devices: [],
    fleet: false,
    fleetRows: [],
  });
  const version = S.version;
  $("mode").value = mode;
  ranges();
  sessionsOptions();
  deviceOptions();
  queueRender();
  if (S.session) {
    const reads = [
      request("devices", "devices", { session: S.session }, (rows) => {
        S.devices = rows;
      }),
    ];
    if (mode === "live" && !dev)
      reads.push(
        request("fleet", "latest", { session: S.session }, (rows) => {
          S.fleetRows = rows;
        }),
      );
    await Promise.all(reads);
  }
  if (version !== S.version) return;
  if (
    !S.devices.some((d) => d.device === S.device && d.instance === S.instance)
  ) {
    const newest = S.fleetRows
      .filter((r) => r.kind === "sample")
      .sort((a, b) => b.sample_ms - a.sample_ms)[0];
    const initial = newest ?? S.devices[0];
    S.device = initial?.device || "";
    S.instance = initial?.instance || "";
  }
  deviceOptions();
  connect();
  await loadScope(target);
}
async function seek(at, anchor = null, halt = true) {
  if (!valid(at)) return;
  if (halt) stopPlay();
  const token = ++seekToken;
  const rows = S.historyRows,
    loaded =
      rows.length && rows[0].received_ms <= at && at <= rows.at(-1).received_ms;
  S.at = at;
  S.anchor = anchor;
  if (loaded) pending.get("window")?.abort();
  if (!loaded) {
    await loadWindow(at, anchor);
    if (token !== seekToken) return;
  }
  if (S.fleet) loadFleet();
  supportSoon();
  queueRender();
}
function findNeighbor(dir) {
  const rows = S.historyRows;
  if (dir > 0)
    return rows.find(
      (r) =>
        r.received_ms > S.at ||
        (r.received_ms === S.at && S.anchor != null && r.id > S.anchor),
    );
  const current = S.fleet
    ? rows.findLast(
        (r) =>
          r.received_ms < S.at ||
          (r.received_ms === S.at && (S.anchor == null || r.id <= S.anchor)),
      )
    : context().last;
  if (current && current.received_ms < S.at) return current;
  return rows.findLast(
    (r) =>
      r.received_ms < S.at ||
      (r.received_ms === S.at && r.id < (S.anchor ?? current?.id)),
  );
}
async function neighbor(dir) {
  let next = findNeighbor(dir);
  if (!next && (dir > 0 ? S.moreAfter : S.moreBefore)) {
    const anchor = context().last?.id;
    if (!(await loadWindow(S.at, anchor))) return;
    next = findNeighbor(dir);
  }
  return next;
}
async function step(dir) {
  stopPlay();
  const ver = S.version,
    target = await neighbor(dir);
  if (target && S.version === ver) await seek(target.received_ms, target.id);
}
async function schedulePlay() {
  const ver = S.version;
  if (!S.playing) return;
  const prev = context().last,
    next = await neighbor(1);
  if (!S.playing || ver !== S.version) return;
  if (!next) {
    stopPlay();
    queueRender();
    return;
  }
  const recorded =
    valid(prev?.receiver_mono_ms) &&
    valid(next.receiver_mono_ms) &&
    prev.received_ms === S.at
      ? next.receiver_mono_ms - prev.receiver_mono_ms
      : next.received_ms - S.at;
  playTimer = setTimeout(
    async () => {
      if (!S.playing || S.version !== ver) return;
      await seek(next.received_ms, next.id, false);
      schedulePlay();
    },
    Math.max(1, recorded / S.speed),
  );
}
async function toggle() {
  if (S.playing) {
    stopPlay();
    queueRender();
    return;
  }
  if (S.at >= (S.timeline?.last ?? Infinity) && !findNeighbor(1))
    await seek(
      S.timeline.first,
      S.historyRows[0]?.received_ms === S.timeline.first
        ? S.historyRows[0].id
        : null,
    );
  S.playing = true;
  queueRender();
  schedulePlay();
}
async function jump(
  at,
  dev = S.device,
  inst = S.instance,
  tab = "overview",
  sid = S.session,
) {
  if ($("drawer").open) $("drawer").close();
  if (
    S.mode !== "history" ||
    sid !== S.session ||
    dev !== S.device ||
    inst !== S.instance
  ) {
    await enter("history", sid, dev, inst, at);
  } else {
    if ((S.from != null && at < S.from) || (S.to != null && at > S.to)) {
      S.from = S.to = null;
      ranges();
      await loadScope(at);
    } else await seek(at);
  }
  navigate(tab);
}
let pollId = 0;
async function pollStatus() {
  const id = ++pollId;
  try {
    const response = await api("status");
    if (id !== pollId) return;
    S.requestFailed = false;
    S.stalePeriods = response.settings?.stale_periods ?? 3;
    S.syncWall = response.server_ms;
    S.syncPerf = performance.now();
    const previous = S.status.session;
    const syncChanged = S.status.settings?.mission_sync !== response.settings?.mission_sync;
    S.status = response;
    if (!booting && syncChanged) queueRender();
    problem("status", response.storage?.error);
    if (
      !booting &&
      S.mode === "live" &&
      previous &&
      previous !== response.session
    ) {
      await bootstrap();
      return;
    }
    display();
  } catch (e) {
    if (id !== pollId) return;
    S.requestFailed = true;
    queueRender();
    problem("status", "状态服务不可用 · " + e.message);
  }
}
async function bootstrap() {
  booting = true;
  await pollStatus();
  if (["2.1", "3.0", "3.1"].includes(S.status.version) && !workbench) {
    workbench = await import("./pages/workbench.js");
    workbench.install(pages);
    buildNav();
    missions = await workbench.setupMissions(queueRender, (message) =>
      problem("missions", message),
    );
  }
  if (["3.0", "3.1"].includes(S.status.version))
    S.registry ??= await api("metrics");
  S.sessions = await api("sessions", { limit: 500 }).catch(() => []);
  if (S.status.session && !S.sessions.some((s) => s.id === S.status.session))
    S.sessions.unshift({ id: S.status.session });
  const hist = S.status.mode === "history";
  $("mode").options[0].disabled = hist;
  await enter(
    hist ? "history" : "live",
    hist ? S.sessions[0]?.id : S.status.session,
  );
  booting = false;
  if (workbench)
    navigate(
      Object.hasOwn(pages, location.hash.slice(1))
        ? location.hash.slice(1)
        : S.tab,
    );
  queueRender();
}
$("brand-mark").append(icon("pulse"));
$("collapse").append(icon("expand"));
$("collapse").onclick = () => {
  document.body.classList.toggle("collapsed");
  $("collapse").setAttribute(
    "aria-expanded",
    String(!document.body.classList.contains("collapsed")),
  );
};
function bindNav(b) {
  b.title = b.textContent;
  b.setAttribute("aria-label", b.title);
  b.replaceChildren(icon(b.dataset.tab), el("span", "nav-label", b.title));
  b.onclick = () => navigate(b.dataset.tab);
}
for (const b of document.querySelectorAll("nav button[data-tab]")) bindNav(b);
function buildNav() {
  const css = el("link");
  css.rel = "stylesheet";
  css.href = "/workbench.css";
  document.head.append(css);
  const nav = document.querySelector("nav");
  nav.replaceChildren();
  for (const [group, items] of workbench.groups) {
    const d = el("details", "navgroup");
    d.open = true;
    d.append(el("summary", "", group));
    for (const [id, label] of items) {
      const b = el("button", "", label);
      b.dataset.tab = id;
      b.dataset.group = group;
      bindNav(b);
      d.append(b);
    }
    nav.append(d);
  }
  document.querySelector(".brand small").textContent = "V3.1";
  set(
    document.querySelector(".product"),
    "机器人运行观测 · 全链路时延分析与实时诊断",
  );
}
window.addEventListener("hashchange", () => {
  if (workbench) navigate(location.hash.slice(1));
});
$("drawer-close").onclick = () => $("drawer").close();
$("device").onchange = (e) => {
  if (e.target.value === "*") pick("", "", true);
  else pick(...JSON.parse(e.target.value));
};
$("session").onchange = () => enter("history", $("session").value);
$("mode").onchange = () =>
  enter($("mode").value, S.session, S.device, S.instance);
$("range").onchange = (e) => {
  if (S.mode === "live") {
    S.range = +e.target.value;
    loadScope();
    if (S.paused) queueRender();
  } else if (e.target.value === "full") {
    S.from = S.to = null;
    loadScope(S.at);
  } else updateTimeline();
};
$("pause").onclick = () => {
  S.paused = !S.paused;
  if (S.paused) {
    S.at = Math.round(nowServer());
    const snapshot = context();
    S.frozenRows = snapshot.all.slice();
    S.frozenTail = snapshot.tail;
  } else {
    S.at = null;
    S.frozenRows = null;
    refreshSupport();
    loadTrend();
    missions?.poll();
  }
  queueRender();
};
$("pid").oninput = () => {
  S.pid = $("pid").value;
  queueRender();
};
$("level").onchange = () => {
  S.level = $("level").value;
  queueRender();
};
updateTimeline = controller({
  seek,
  step,
  toggle,
  speed: (v) => {
    S.speed = v;
    if (S.playing) {
      clearTimeout(playTimer);
      schedulePlay();
    }
  },
  custom: (_a, _b, f, t) => {
    const lo = Date.parse(f),
      hi = Date.parse(t);
    if (!valid(lo) || !valid(hi) || lo > hi) {
      problem("action", "请填写有效的起止时间");
      return;
    }
    problem("action", null);
    stopPlay();
    S.from = lo;
    S.to = hi;
    S.historyRows = [];
    loadScope(S.at);
  },
});
document.addEventListener("rs-notice", (e) => problem("action", e.detail));
document.addEventListener("visibilitychange", () => {
  if (!document.hidden) {
    pollStatus();
    missions?.poll();
    queueRender();
  }
});
const ticker = setInterval(() => {
  if (document.hidden || booting) return;
  display();
  statusTick++;
  if (S.tab === "latency" && S.mode === "live" && !S.paused) queueRender();
  if (statusTick % 4 === 0) {
    pollStatus();
    if (S.tab === "collection") emit("collection-refresh");
    if (S.mode === "live" && !S.paused) {
      missions?.poll();
      if (S.fleet) loadFleet();
      if (S.tab === "incidents" || eventsSince) {
        eventsSince = 0;
        refreshSupport();
      }
    }
  }
  if (
    statusTick % 60 === 0 &&
    S.mode === "live" &&
    !S.paused &&
    S.tab === "overview"
  )
    loadTrend();
}, 1000);
window.addEventListener(
  "pagehide",
  () => {
    stream?.close();
    stopPlay();
    pending.forEach((c) => c.abort());
    clearInterval(ticker);
    clearTimeout(supportTimer);
    cancelAnimationFrame(frame);
    view?.dispose?.();
  },
  { once: true },
);
bootstrap().catch((e) => problem("startup", e.message));
