import { api } from "../core/api.js";
import { S } from "../core/store.js";
import { fmt, valid, clock, continuous } from "../core/metrics.js";
import {
  el,
  panel,
  kv,
  button,
  note,
  select,
  drawer,
  set,
} from "../components/ui.js";
import { table } from "../components/tables.js";
import { spatial, phases } from "../components/spatial.js";
import { vision } from "../core/evidence.js";

export function asset(endpoint, args) {
  return "/api/" + endpoint + "?" + new URLSearchParams(args);
}
export function download(parent, label, url) {
  const a = el("a", "download", label);
  a.href = url;
  a.download = "";
  parent.append(a);
  return a;
}
export function saveJson(name, doc) {
  const url = URL.createObjectURL(
    new Blob([JSON.stringify(doc, null, 2)], { type: "application/json" }),
  );
  const a = el("a");
  a.href = url;
  a.download = name;
  a.click();
  setTimeout(() => URL.revokeObjectURL(url), 1000);
}
export function liveSpace(c) {
  const ros = c.data.ros || {},
    v = ros.values || {};
  const available = (k) =>
    ros.available &&
    !ros.rates?.[k]?.timeout &&
    !(
      valid(ros.rates?.[k]?.age_s) &&
      valid(ros.timeout_s) &&
      ros.rates[k].age_s > ros.timeout_s
    );
  const nav = available("/exploration/status")
    ? v["/exploration/status"] || {}
    : {};
  const t = ["/exploration/imu_odom", "/odom"].find(
    (k) => available(k) && valid(v[k]?.x) && valid(v[k]?.y) && v[k].frame,
  );
  const pose = t ? v[t] : null,
    frame = pose?.frame,
    plan = v["/exploration/global_path"],
    goal = v["/exploration/target"];
  const track = [];
  let prev;
  if (frame)
    for (const r of c.rows) {
      const rs = r.data?.ros,
        p = rs?.values?.[t];
      if (
        !rs?.available ||
        rs.rates?.[t]?.timeout ||
        p?.frame !== frame ||
        !valid(p.x) ||
        !valid(p.y)
      ) {
        prev = null;
        continue;
      }
      if (
        track.length &&
        (!prev ||
          !continuous(prev, r) ||
          prev.data.ros.adapter_id !== rs.adapter_id)
      )
        track.push([null, null, "UNKNOWN", null]);
      track.push([p.x, p.y, "UNKNOWN", r.received_ms]);
      prev = r;
    }
  return {
    id: "telemetry/" + S.session + "/" + S.instance + "/" + frame,
    frame,
    pose,
    trajectory: track,
    path:
      frame && available("/exploration/global_path") && plan?.frame === frame
        ? plan.xy
        : [],
    target:
      frame && available("/exploration/target") && goal?.frame === frame
        ? goal
        : null,
    scan: frame && ros.scan?.frame === frame ? ros.scan.points : [],
    label: c.last ? "接收 " + clock(c.last.received_ms) : "等待位姿",
    nav,
  };
}
const labels = {
  table: "桌子",
  chair: "椅子",
  cabinet: "柜子",
  cardboard_box: "纸箱",
  bottle: "瓶子",
};
const named = (k) => labels[k] || k;
export function overviewBusiness(root, actions) {
  const p = panel(root, "机器人位置与任务", 7, "当前设备的遥测坐标系"),
    m = spatial(p, (k, t) => {
      if (k === "time") actions.jump(t, S.device, S.instance, "overview");
    });
  const empty = note(p, "");
  empty.hidden = true;
  const info = panel(root, "任务与感知", 5),
    vals = kv(info),
    nav = el("div", "actions");
  info.append(nav);
  for (const [id, t] of [
    ["exploration", "查看探索归档"],
    ["vision", "核查视觉链路"],
    ["network", "核查通信"],
  ])
    nav.append(button(t, () => actions.navigate(id), "link"));
  let previous;
  return {
    update(c) {
      const id = c.last?.id + "/" + c.stale;
      if (id === previous) return;
      previous = id;
      const d = liveSpace(c),
        v = vision(c);
      const hasSpace = Boolean(d.pose || d.path?.length || d.scan?.length);
      p.querySelector(".mapbox").hidden = !hasSpace;
      p.hidden = !hasSpace;
      info.classList.toggle("span-12", !hasSpace);
      info.classList.toggle("span-5", hasSpace);
      info.classList.toggle("summary-wide", !hasSpace);
      if (hasSpace && empty.parentNode !== p) p.append(empty);
      else if (!hasSpace && empty.parentNode !== info)
        info.insertBefore(empty, nav);
      empty.hidden = hasSpace;
      if (hasSpace) m.update(d);
      else
        set(
          empty,
          c.data.ros?.available
            ? "本时刻未记录可用的同帧位姿。可从任务归档查看已保存的地图、轨迹及定位证据。"
            : "此设备没有可用的定位快照。接入里程计观察器后可在这里查看实际轨迹。",
        );
      vals([
        ["当前任务", d.nav?.state || "缺少当前任务状态"],
        ["运动阶段", d.nav?.current_motion || d.nav?.reason],
        [
          "当前位置",
          d.pose
            ? fmt(d.pose.x, 2) + ", " + fmt(d.pose.y, 2) + " m"
            : "缺少同帧位姿",
        ],
        [
          "探索距离",
          valid(d.nav.distance_m) ? fmt(d.nav.distance_m, 2) + " m" : null,
        ],
        [
          "视觉输入 / 输出",
          fmt(v.input_fps) + " / " + fmt(v.detection_fps) + " FPS",
        ],
        [
          "推理 / 本地输入至结果",
          fmt(v.inference_ms) +
            " / " +
            fmt(v.local_arrival_to_result_ms) +
            " ms",
        ],
      ]);
    },
    dispose: () => m.dispose(),
  };
}

export function missionView(root, actions, kind) {
  const archive = panel(
    root,
    kind === "plans"
      ? "规划记录与 DFS 拓扑"
      : kind === "vision"
        ? "视觉证据与空间定位"
        : kind === "map"
          ? "地图与定位"
          : "房间探索与物体统计",
    8,
  );
  const scopeNote = note(archive, "选择任务归档查看其保存时刻的结果"),
    side = panel(root, "任务归档摘要", 4),
    facts = kv(side);
  const roomReport =
    kind === "exploration" ? el("figure", "room-report") : null;
  const syncNote = el("div", "meta");
  if (roomReport) {
    syncNote.hidden = true;
    roomReport.hidden = true;
    archive.append(syncNote, roomReport, el("h3", "", "交互地图与轨迹"));
  }
  function showRoomReport(m) {
    if (!roomReport) return;
    roomReport.replaceChildren();
    roomReport.hidden = !m;
    if (!m) return;
    const file = m.files.find((f) => f.id === "room");
    if (!file) {
      note(roomReport, "该任务未保存房间统计原图（room-summary.png）。");
      return;
    }
    const link = el("a"),
      img = el("img");
    link.href = asset("mission-asset", { id: m.id, kind: file.id });
    link.target = "_blank";
    link.rel = "noopener";
    link.title = "在新标签页查看原尺寸";
    img.alt = "房间探索与物体统计原图 · " + m.id;
    img.onerror = () => {
      if (!roomReport.contains(img)) return;
      roomReport.replaceChildren();
      note(roomReport, "无法读取该任务的 " + file.name + "。");
    };
    link.append(img);
    roomReport.append(
      link,
      el("figcaption", "meta", file.name + " · 点击图片查看原尺寸"),
    );
    img.src = S.missionRevision
      ? asset("mission-asset", { id: m.id, kind: file.id, v: S.missionRevision })
      : link.href;
  }
  let photoParent = side;
  if (kind === "vision") {
    photoParent = panel(root, "同帧识别图像", 8);
    root.insertBefore(photoParent, archive);
    archive.className = "panel span-12";
    root.insertBefore(side, archive);
  }
  const caption = note(photoParent, ""),
    detailHost = el("div", "evidence-image");
  photoParent.append(detailHost);
  const tools = el("div", "actions");
  side.append(tools);
  const listPanel = panel(
    root,
    kind === "plans" ? "规划请求与结果" : "已定位物体",
    12,
  );
  const list = table(
    listPanel,
    kind === "plans"
      ? ["源时间 s", "运动", "目标 x / y", "结果", "原因"]
      : ["编号", "类别", "位置 m", "置信度", "观测数", "定位方式", "识别证据"],
    { limit: 8, search: true },
  );
  const counts = table(
    panel(root, "分类统计", 6, "原报告分别统计逐帧框与去重后的空间实例"),
    ["类别", "二维检测框", "定位实例"],
  );
  const dist = table(panel(root, "分阶段行驶距离", 6, "导航统计 · 米"), [
    "阶段",
    "距离 m",
  ]);
  const edges =
    kind === "plans"
      ? table(panel(root, "DFS 已保存路径", 12), [
          "路径编号",
          "起点 → 终点",
          "实际长度 m",
          "状态",
          "尝试 / 遍历",
          "详情",
        ])
      : null;
  const records =
    kind === "vision"
      ? panel(
          root,
          "逐帧检测记录",
          12,
          "归档 detections.jsonl · 按原文件顺序读取",
        )
      : null;
  let mission = null,
    ctrl = null,
    dead = false,
    lastKey = null,
    timed = [],
    breaks = new Set(),
    playing = 0,
    lastStamp = null;
  let offset = 0,
    frameRows = null,
    frameButton = null,
    frameStatus = null;
  if (records) {
    frameButton = button("读取逐帧检测", async () => {
      const source = mission,
        signal = ctrl?.signal;
      if (!source || !signal || offset == null) return;
      frameButton.disabled = true;
      try {
        const page = await api(
          "detections",
          { id: source.id, offset, limit: 12 },
          signal,
        );
        if (dead || signal.aborted || source !== mission) return;
        frameRows(
          page.frames.map((f) => [
            f.stamp_ns,
            f.optical_frame,
            [f.width, f.height].join(" × "),
            f.box_count,
            {
              text: "查看检测框",
              action: () =>
                drawer("曝光 " + f.stamp_ns + " ns", (box) => {
                  kv(box)([
                    ["分段", f.segment],
                    ["源任务", f.mission_id],
                    ["坐标系", f.map_frame],
                    ["几何状态", f.geometry],
                  ]);
                  table(box, [
                    "类别",
                    "置信度",
                    "像素框 xyxy",
                    "轨迹编号",
                    "空间实例",
                  ])(
                    f.detections.map((d) => [
                      named(d.class),
                      fmt(d.confidence, 3),
                      d.bbox_xyxy?.join(", "),
                      d.track_id,
                      d.object_id ?? "待定位",
                    ]),
                  );
                }),
            },
          ]),
        );
        offset = page.next_offset;
        set(
          frameStatus,
          "本批 " +
            page.frames.length +
            " 帧 · " +
            (offset == null ? "已至文件末尾" : "可继续读取下批"),
        );
        set(frameButton, "读取下一批帧");
      } catch (e) {
        if (!signal.aborted) set(frameStatus, e.message);
      } finally {
        if (!dead && !signal.aborted) frameButton.disabled = offset == null;
      }
    });
    frameStatus = note(records, "");
    records.append(frameButton);
    frameRows = table(
      records,
      ["曝光时间 ns", "光学坐标系", "图像像素", "二维框数", "证据"],
      { limit: 12 },
    );
  }
  const playback = el("div", "actions");
  const scrub = el("input");
  scrub.type = "range";
  scrub.step = "any";
  scrub.setAttribute("aria-label", "任务传感器时间");
  const play = button("播放任务轨迹", () => {
    if (playing) {
      halt();
      return;
    }
    if (+scrub.value >= +scrub.max) scrub.value = scrub.min;
    const start = performance.now(),
      base = +scrub.value;
    set(play, "暂停任务轨迹");
    playing = setInterval(() => {
      const t = Math.min(+scrub.max, base + (performance.now() - start) / 1000);
      scrub.value = t;
      atStamp(t);
      if (t >= +scrub.max) halt();
    }, 150);
  });
  const final = button("返回最终快照", () => {
    halt();
    lastKey = null;
    read();
  });
  const jump = button("定位对应遥测样本", () => {
    const a = mission?.link.anchors?.find((a) => a.scan_stamp_s === lastStamp);
    if (a)
      actions.jump(
        a.received_ms,
        mission.link.device,
        mission.link.instance,
        "overview",
        mission.link.telemetry_session,
      );
  });
  const clockNote = el("span", "meta");
  playback.append(play, scrub, final, jump, clockNote);
  archive.append(playback);
  playback.hidden = true;
  function halt() {
    clearInterval(playing);
    playing = 0;
    set(play, "播放任务轨迹");
  }
  function atStamp(t) {
    if (!mission || !timed.length) return;
    if (roomReport) roomReport.hidden = true;
    let lo = 0,
      hi = timed.length;
    while (lo < hi) {
      const m = (lo + hi) >> 1;
      if (timed[m][3] <= t) lo = m + 1;
      else hi = m;
    }
    const segment = timed.slice(0, lo),
      point = segment.at(-1);
    lastStamp = point?.[3];
    map.update({
      id: mission.id + "/track",
      frame: mission.frame,
      trajectory: segment.flatMap((p) =>
        breaks.has(p) ? [[null, null, p[2], null], p] : [p],
      ),
      label: "源扫描时间 " + fmt(t, 3) + " s",
    });
    set(
      clockNote,
      "源时刻 " + fmt(t, 3) + " s · 已记录 " + segment.length + " 点",
    );
    jump.hidden = !(
      mission.link.telemetry_session &&
      mission.link.device &&
      mission.link.instance &&
      mission.link.anchors?.some((a) => a.scan_stamp_s === lastStamp)
    );
    facts([
      ["观测阶段", phases[point?.[2]]?.[0]],
      [
        "最后已记录位姿 x/y m",
        point ? fmt(point[0], 2) + ", " + fmt(point[1], 2) : "—",
      ],
      ["源时间 s", fmt(lastStamp, 3)],
    ]);
    list([]);
    counts([]);
    dist([]);
    edges?.([]);
    if (records) records.hidden = true;
    tools.replaceChildren();
    detailHost.replaceChildren();
    set(
      caption,
      "此刻只有带源扫描时间的轨迹可用；物体和占据栅格保存在最终快照中。",
    );
  }
  scrub.oninput = () => {
    halt();
    atStamp(+scrub.value);
  };
  function photo(o) {
    map.select(o.id);
    detailHost.replaceChildren();
    set(
      caption,
      o.id +
        " · " +
        named(o.class) +
        " · " +
        (o.method || "定位方法缺失") +
        " · 不确定度 " +
        fmt(o.uncertainty_m, 2) +
        " m",
    );
    if (o.view?.available) {
      const linked =
        mission.link.telemetry_session === S.session &&
        mission.link.device === S.device &&
        mission.link.instance === S.instance;
      detailHost.append(
        el(
          "small",
          "meta",
          (linked ? "关联任务最终快照" : "独立任务归档") +
            " · " +
            mission.id +
            " · 曝光 " +
            o.view.stamp_ns +
            " ns",
        ),
      );
      const im = el("img");
      im.loading = "lazy";
      im.alt = o.id + " 同帧原始标注证据";
      im.src = asset("mission-asset", {
        id: mission.id,
        kind: "photo",
        object: o.id,
      });
      detailHost.append(im);
      detailHost.append(
        el(
          "small",
          "meta",
          "已保存的同帧检测框 · 源时间 " +
            o.view.stamp_ns +
            " ns · 置信度 " +
            fmt(o.view.confidence, 3),
        ),
      );
    }
    if (o.first_seen_ns != null)
      detailHost.append(
        el(
          "small",
          "meta",
          "首次 / 末次观测 ns · " + o.first_seen_ns + " / " + o.last_seen_ns,
        ),
      );
  }
  const map = spatial(archive, (k, v) => {
    if (k === "time" && timed.length) {
      halt();
      scrub.value = v;
      atStamp(v);
    }
    if (k === "object") photo(v);
    if (k === "node")
      drawer("DFS 节点 " + v.id, (box) =>
        kv(box)([
          ["节点 / 父节点", v.id + " / " + v.parent],
          ["坐标 m", v.pose?.join(", ")],
          ["邻居", v.neighbors?.join(", ")],
          ["已访问 / 完成", v.visited + " / " + v.complete],
          ["建立时间 s", v.created],
        ]),
      );
  });
  async function read() {
    if (roomReport) {
      const message = {
        connecting: "归档同步已启动，正在等待鲁班猫上的最新统计图。",
        connected: "归档同步已连接，新图发布后会自动同步到电脑。",
        retrying: "归档同步中断，正在自动重连。当前显示上次收到的结果。",
        "config-error": "归档同步配置有误，请检查电脑端的同步设置。",
      }[S.status.settings?.mission_sync];
      syncNote.hidden = S.mode !== "live" || !message;
      set(syncNote, message || "");
    }
    const id = S.mission || "";
    const key = id ? id + "/" + S.missionRevision : String(S.followMission);
    if (lastKey === key) return;
    lastKey = key;
    ctrl?.abort();
    ctrl = new AbortController();
    halt();
    timed = [];
    playback.hidden = true;
    if (records) {
      records.hidden = true;
      frameRows([]);
      offset = 0;
      set(frameButton, "读取逐帧检测");
      set(frameStatus, "");
      frameButton.disabled = false;
    }
    edges?.([]);
    mission = null;
    showRoomReport(null);
    map.update({ id: "empty", label: "未选择归档" });
    facts([]);
    list([]);
    counts([]);
    dist([]);
    tools.replaceChildren();
    detailHost.replaceChildren();
    set(caption, "");
    if (!id) {
      set(
        scopeNote,
        S.followMission
          ? "等待最新任务归档。跨设备查看时请确认电脑端已开启归档同步。"
          : "从顶部“任务归档”选择一个快照。归档结果与遥测光标独立。",
      );
      return;
    }
    const signal = ctrl.signal;
    try {
      const m = await api("mission", { id }, signal);
      if (dead || signal.aborted) return;
      mission = m;
      showRoomReport(m);
      if (records) records.hidden = false;
      const s = m.summary,
        o = m.semantic,
        phaseFields = {
          DFS: "dfs_distance_m",
          BACKTRACK: "backtrack_distance_m",
          FRONTIER: "frontier_distance_m",
          HOME: "home_distance_m",
          VISUAL: "visual_distance_m",
        };
      breaks = new Set(
        m.trajectory.filter(
          (p, i) => i > 0 && valid(p[3]) && !valid(m.trajectory[i - 1][3]),
        ),
      );
      timed = m.trajectory.filter((p) => valid(p[3]));
      if (timed.some((p, i) => i && p[3] < timed[i - 1][3])) timed = [];
      if (timed.length) {
        playback.hidden = false;
        scrub.min = timed[0][3];
        scrub.max = timed.at(-1)[3];
        scrub.value = scrub.min;
        jump.hidden = true;
        set(clockNote, "测得源扫描时间 · 秒");
      }
      const joined =
        m.link.telemetry_session === S.session &&
        m.link.device === S.device &&
        m.link.instance === S.instance;
      set(
        scopeNote,
        "最终快照 · " +
          m.id +
          " · " +
          (joined ? "归档声明关联此遥测实例" : "独立任务归档") +
          "。轨迹 CSV 无源时刻的点只展示空间顺序。",
      );
      map.update({
        id: m.id,
        frame: m.frame,
        label:
          "任务最终快照" +
          (m.scan.xy.length && m.scan.frame === m.frame
            ? " · 激光为首帧 " + m.scan.stamp_ns + " ns"
            : ""),
        map: m.map,
        mapUrl: m.map.resolution
          ? asset("mission-asset", { id, kind: "map" })
          : null,
        trajectory: m.trajectory,
        path: m.route,
        topology: m.topology,
        frontiers: m.frontiers,
        scan: m.frame && m.scan.frame === m.frame ? m.scan.xy : [],
        objects: m.aligned_objects ? m.objects : [],
        pose: s.robot_pose,
        home: s.home_pose,
        target: s.target,
      });
      facts([
        [
          "状态 / 阶段",
          [s.state, s.current_motion].filter(Boolean).join(" · "),
        ],
        ["结束原因", s.reason],
        [
          "探索距离 / 仿真耗时",
          fmt(s.distance_m, 2) + " m / " + fmt(s.elapsed_sim_s, 1) + " s",
        ],
        [
          "返航误差",
          valid(s.home_error_m) ? fmt(s.home_error_m, 3) + " m" : "未记录",
        ],
        [
          "可达自由覆盖率",
          valid(s.reachable_free_coverage)
            ? fmt(100 * s.reachable_free_coverage) + "%"
            : "缺少独立真值",
        ],
        [
          "定位实例 / 类别",
          fmt(o.confirmed_total, 0) + " / " + fmt(o.confirmed_classes, 0),
        ],
        [
          "二维框 / 待定位轨迹",
          Object.keys(o.per_class || {}).length
            ? Object.values(o.per_class).reduce(
                (n, c) => n + c.detections_2d,
                0,
              ) +
              " / " +
              fmt(m.pending, 0)
            : "未采集",
        ],
        [
          "相机处理帧 / 推理 P95",
          fmt(o.frames, 0) +
            " / " +
            fmt(o.performance?.inference_ms?.p95) +
            " ms",
        ],
        [
          "DFS 节点 / 路径",
          m.topology.nodes.length + " / " + m.topology.edges.length,
        ],
        [
          "规划次数 / 失败",
          fmt(s.plans, 0) + " / " + fmt(s.planning_failures, 0),
        ],
      ]);
      counts(
        Object.entries(o.per_class || {}).map(([k, r]) => [
          named(k),
          r.detections_2d,
          r.confirmed,
        ]),
      );
      dist(
        Object.entries(phaseFields).map(([k, f]) => [
          phases[k][0],
          fmt(s[f], 2),
        ]),
      );
      list(
        kind === "plans"
          ? m.plans.map((x) => [
              x.time,
              x.motion,
              fmt(x.goal_x) + " / " + fmt(x.goal_y),
              x.planned ? "规划通过" : "规划失败",
              x.final_failure || x.direct_failure || "—",
            ])
          : m.objects.map((v) => [
              { text: v.id, action: () => photo(v) },
              named(v.class),
              (v.map_xy_m || []).join(", "),
              fmt(v.confidence, 3),
              v.observations,
              v.method,
              {
                text: v.view?.available ? "查看同帧照片" : "查看定位",
                action: () => photo(v),
              },
            ]),
      );
      edges?.(
        m.topology.edges.map((e) => [
          e.id,
          e.from + " → " + e.to,
          fmt(e.length, 2),
          e.state,
          e.attempts + " / " + e.traversed,
          {
            text: "查看路径",
            action: () => {
              map.select("edge/" + e.id);
              drawer("DFS 路径 " + e.id, (box) =>
                kv(box)([
                  ["状态", e.state],
                  ["失败记录", e.failure || "无记录"],
                  ["实测轨迹点", e.trajectory.length],
                  ["目标", e.goal?.join(", ")],
                  ["长度 m", e.length],
                ]),
              );
            },
          },
        ]),
      );
      if (kind === "vision" && m.objects.length)
        photo(m.objects.find((x) => x.view?.available) || m.objects[0]);
      if (!m.aligned_objects && m.objects.length)
        set(caption, "物体坐标系或任务标识不匹配，单列物体证据。");
      if (m.issues.length) set(caption, m.issues.join(" · "));
      tools.append(
        button("生成当前图层 PNG", () =>
          map.exportPng().catch((e) => set(caption, e.message)),
        ),
      );
      tools.append(
        button("导出任务分析 JSON", () =>
          saveJson(m.id + "-analysis.json", {
            product: "RobotScope 3.1",
            generated_utc: new Date().toISOString(),
            source: m.id,
            ...m,
          }),
        ),
      );
      for (const f of m.files.filter((f) =>
        ["room", "trajectory"].includes(f.id),
      ))
        download(
          tools,
          f.name,
          asset("mission-asset", { id, kind: f.id, download: 1 }),
        );
    } catch (e) {
      if (!signal.aborted && !dead) set(scopeNote, e.message);
    }
  }
  return {
    update: read,
    dispose() {
      dead = true;
      halt();
      ctrl?.abort();
      map.dispose();
    },
  };
}
