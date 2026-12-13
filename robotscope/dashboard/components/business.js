import { S } from "../core/store.js";
import { fmt, clock, ts, valid, reasonText } from "../core/metrics.js";
import {
  channels,
  vision,
  measures,
  scenarios,
  evidenceValue,
} from "../core/evidence.js";
import {
  el,
  set,
  panel,
  kv,
  button,
  select,
  badge,
  note,
  drawer,
} from "./ui.js";
import { table } from "./tables.js";

const pageMetrics = {
  overview: [
    [
      "当前任务与位置",
      "ROS 探索节点上报 state、current_motion；位姿由里程计 x、y、yaw 给出，单位 m、rad。检查源 frame 和接收时间后才可联读。",
    ],
  ],
  hardware: [
    [
      "CPU 与内存",
      "整机占用来自 /proc/stat。进程用时以一核为 100%；RSS、MemAvailable 分别反映进程驻留与系统可供分配的内存。",
    ],
    [
      "NPU 与热区",
      "从驱动读取各引擎负载与热区。与同模型推理 P95、排队、可用频率和其他工作负载同时比较。",
    ],
  ],
  process: [
    [
      "实例和生命周期",
      "PID 与 /proc 启动 tick 共同标识一次运行。初见、末见、CPU、FD 都取自观测范围。末见时刻后的退出原因要从监督器或日志取得。",
    ],
  ],
  network: [
    [
      "业务传输",
      "DDS 图给出端点数和已公开的 QoS。接收与源戳节奏属于当前观察点；跨机时延还需要双方标识和时钟误差。",
    ],
    [
      "中间件丢失数",
      "订阅所用 RMW 支持 message_lost 时展示其累计报告数。即使记录为零也不能证明发布到所有订阅者的全链路无丢包。",
    ],
  ],
  robot: [
    [
      "传感器与执行反馈",
      "IMU 来自 /imu 的三轴加速度 m/s²、角速度 rad/s；雷达是当前 LaserScan 距离与角度换算的平面点。控制请求与实测里程计各有源时刻。",
    ],
  ],
  map: [
    [
      "地图与定位",
      "map.yaml 的 resolution、origin、yaw 和占据阈值解释每个 PGM 像素。坐标按米显示，历史地图需要对应时刻的栅格。",
    ],
  ],
  exploration: [
    [
      "任务进展",
      "距离是导航节点累计里程 m，时间为仿真秒。阶段由归档轨迹记录；覆盖率需要有定义的真值和可达区域分母。",
    ],
  ],
  plans: [
    [
      "规划与实际执行",
      "规划事件取源时刻、目标和结果。DFS 存档中 length 单位 m，trajectory 是已走路径；实际运动与规划输出分别保留。",
    ],
  ],
  vision: [
    [
      "语义物体与二维框",
      "detections.jsonl 按源曝光时刻记录类别、置信度和像素框。objects.json 按融合后的空间实例去重并记录定位法及不确定度 m。",
    ],
  ],
  patrol: [
    [
      "巡检覆盖",
      "survey-summary.json 按归档区段计算有效帧、运动距离和停止反馈。odom 网格覆盖受漂移及场景边界影响。",
    ],
  ],
  performance: [
    [
      "开关实验",
      "输出 Hz 为接收端计数 / 观测跨度，执行耗时来自视觉埋点。设备、模型、图像、预热与限帧一致时才比较。",
    ],
  ],
  experiments: [
    [
      "A/B 与定位误差",
      "比较相同场景、相同终态的归档行，差值为 B−A，相对变化以非零 A 为分母。空间误差来自独立真值配准后的匹配。",
    ],
  ],
  training: [
    [
      "训练曲线",
      "Ultralytics results.csv 每行代表一个 Epoch。mAP50 取 IoU 0.50，mAP50–95 按一系列 IoU 求均值。PR 曲线与混淆矩阵需结合数据划分、类别和阈值。",
    ],
  ],
  collection: [
    [
      "录制与训练有效性",
      "消息条数来自源分片，训练样本还需时间、雷达、专家决策及反馈通过校验。缺失通道、丢弃和采集负载要按会话与角色查明。",
    ],
  ],
  history: [
    [
      "窗口统计",
      "单实例有效样本计算均值和最近秩分位数。时间加权仅纳入同一单调时钟的连续间隔；缺失与有效零单独计数。",
    ],
  ],
  reports: [
    [
      "来源与生成时刻",
      "文件更新时间属于主机文件系统，任务结果属于源归档。下载原图保留原文件字节，生成的 JSON 另带生成时间与来源。",
    ],
  ],
  events: [
    [
      "事件频度",
      "时间线以 Server 接收时间归档，直方图对应已载筛选结果。观察到事件的时刻与设备根因发生时刻可能有偏差。",
    ],
  ],
  incidents: [
    [
      "窗口覆盖",
      "根据 Receiver 单调时钟统计触发前后实收样本和时长。窗口完整性、是否恢复与事件因果关系各自需要证据。",
    ],
  ],
  settings: [
    [
      "实例配置",
      "采样内 metadata.parameters 保存 Agent 启动设置；历史规则从所属观察器快照读取。服务端配额和权限属于当前打开的服务。",
    ],
  ],
};
export function guide(
  parent,
  c,
  actions,
  initial = "resource",
  page = "overview",
) {
  const wrap = el("details", "guide span-12"),
    title = el("summary", "", "业务排查与指标说明");
  wrap.append(title);
  parent.append(wrap);
  const picker = select(
    "故障排查场景",
    Object.entries(scenarios).map(([k, v]) => [k, v[0]]),
    draw,
  );
  picker.value = initial;
  wrap.append(picker);
  const text = kv(wrap),
    body = el("div", "actions");
  wrap.append(body);
  let last;
  function draw() {
    const ctx = c();
    if (!ctx) return;
    const [name, keys, next, less, unknown, tab] = scenarios[picker.value];
    const matched = channels(ctx).filter(
      (ch) => topicFor(picker.value, ch.role) && ch.r,
    );
    const vals = keys.map((k) => [
      measures[k][0],
      k === "topic" || k === "age"
        ? matched
            .map(
              (ch) =>
                ch.topic +
                " · " +
                fmt(ch.r[measures[k][1]]) +
                " " +
                measures[k][2],
            )
            .join(" / ") || "未取得话题测量"
        : evidenceValue(ctx, k),
    ]);
    const eventTypes = {
      input: /sensor|vision|interface|sequence/,
      output: /vision|inference|business_rule/,
      inference: /inference|cpu_|business_rule|thermal/,
      camera: /sensor|vision/,
      scan: /sensor|qos/,
      imu: /sensor|qos|transform/,
      qos: /qos|endpoints/,
      peer: /link_|reconnect|sequence|interface/,
      task: /task_|plan|stop_|sensor/,
      control: /stop_|commands|sensor|qos/,
      resource: /cpu_|rss_|thread_|fd_|thermal|throttled/,
      backlog: /business_rule|inference|vision/,
      response: /vision|stop_|link_|business_rule/,
    };
    const related = (ctx.events || [])
      .filter(
        (e) =>
          e.at_ms <= ctx.time &&
          eventTypes[picker.value]?.test(e.type) &&
          (!ctx.last ||
            (e.device === ctx.last.device && e.instance === ctx.last.instance)),
      )
      .slice(0, 4);
    const key = JSON.stringify([
      picker.value,
      vals,
      related.map((e) => e.id),
      ctx.last?.id,
    ]);
    if (last === key) return;
    last = key;
    text([
      ...vals,
      [
        "同时段关联事件",
        related.length
          ? related.map((e) => clock(e.at_ms) + " " + e.type).join(" · ")
          : "已加载范围没有匹配的事件",
      ],
      ["应核查的证据", next],
      ["降低怀疑优先级的条件", less],
      ["仍待确认", unknown],
      [
        "观测范围",
        ctx.last
          ? ts(ctx.last.received_ms) +
            " · " +
            ctx.last.device +
            " / " +
            ctx.last.instance
          : "所选范围缺少样本",
      ],
    ]);
    body.replaceChildren(
      button("打开相关视图", () => actions.navigate(tab)),
      button("查看指标口径", () =>
        drawer(name, (box) => {
          const list = kv(box);
          list(
            keys.map((k) => [
              measures[k][0] + " · " + measures[k][2],
              measures[k][3],
            ]),
          );
        }),
      ),
    );
    if (pageMetrics[page])
      body.append(
        button("本页指标说明", () =>
          drawer("本页指标说明", (box) => kv(box)(pageMetrics[page])),
        ),
      );
    for (const e of related)
      body.append(
        button(
          clock(e.at_ms) + " " + e.type,
          () => actions.jump(e.at_ms, e.device, e.instance, "events"),
          "link",
        ),
      );
  }
  wrap.ontoggle = () => {
    if (wrap.open) draw();
  };
  return () => {
    if (wrap.open) draw();
  };
}
function topicFor(key, role) {
  const relevant = {
    camera: ["相机"],
    input: ["相机", "视觉结果"],
    scan: ["激光雷达"],
    imu: ["IMU", "里程计"],
    control: ["控制请求与反馈"],
    task: ["导航与探索", "里程计"],
  };
  return !relevant[key] || relevant[key].includes(role);
}
export function commOverview(root, actions) {
  const mesh = panel(
    root,
    "设备与业务通信总览",
    7,
    "已登记的 Agent → 本次遥测接收服务",
  );
  const peers = el("div", "peer-list");
  mesh.append(peers);
  const issues = panel(root, "此刻需要核查", 5),
    notices = el("div", "comm-issues");
  issues.append(notices);
  const topicPanel = panel(
    root,
    "ROS 2 Topic 通信状态",
    12,
    "区分发布端点、源消息时间与观察器实际接收",
  );
  const topicList = table(
    topicPanel,
    [
      "业务",
      "Topic",
      "状态",
      "发布 / 订阅端点",
      "观察接收 Hz",
      "业务端埋点 Hz",
      "源戳节奏 Hz",
      "距接收 s",
      "证据",
    ],
    { limit: 8, search: "搜索业务或 Topic", key: (r) => r[1] },
  );
  const latency = panel(root, "业务链路延迟分析", 7, "同一视觉进程 · 毫秒"),
    stages = kv(latency);
  const evt = panel(root, "通信事件与故障关联", 5),
    eventList = table(evt, ["时间", "事件", "定位"], { limit: 5 });
  const windows = table(evt, ["关联故障窗口", "触发类型", "查看证据"], {
    limit: 4,
    empty: "此范围没有通信触发的故障窗口",
  });
  const commEvent =
    /sensor|link_|dds_|endpoints|sequence|vision|interface|qos|task_|feedback|business_rule/;
  let ctx, peerKey, issueKey;
  function detail(ch) {
    drawer(ch.topic, (box) => {
      kv(box)([
        ["状态", ch.status],
        ["观察器所在 DDS 域", ctx.data.ros?.domain],
        ["源消息时间戳 ns", ch.r?.source_stamp_ns],
        ["间隔 / 相对近期均值抖动 ms",fmt(ch.r?.interval_ms)+" / "+fmt(ch.r?.jitter_ms)],
        ["观察器回调执行 ms",fmt(ch.r?.callback_ms,3)],
        ["回调排队 / 队列积压","当前 RMW 未提供"],
        ["Header 龄期 ms",fmt(ch.r?.data_age_ms)],
        ["业务序列缺口",ch.r?.sequence_gap],
        ["序列化前至回调 ms",fmt(ch.r?.prepare_to_callback_ms)+" · "+(ch.r?.delay_method||"不可测")+" · 估计误差 "+fmt(ch.r?.error_ms)],
        ["源坐标系", ch.r?.frame],
        ["实际接收数", ch.r?.received],
        ["最近载荷解析错误", ch.r?.decode_error ?? "本次未报告"],
        ["发布端实测 Hz", "未单独埋点"],
        ["本地接收频率", measures.topic[3]],
        ["接收龄期", measures.age[3]],
        ["超时配置", fmt(ctx.data.ros?.timeout_s) + " 秒"],
        ["DDS 报告丢失", ch.r?.dds_reported_lost ?? "当前观测未取得"],
        [
          "端点策略冲突",
          ch.conflicts.join(" / ") || "所列端点未见可靠性或持久性冲突",
        ],
      ]);
      table(box, ["端点", "节点", "可靠性", "持久性", "depth"])(
        ["publishers", "subscribers"].flatMap((k) =>
          (ch.g[k] || []).map((q) => [
            k,
            q.node,
            q.reliability,
            q.durability,
            q.depth,
          ]),
        ),
      );
    });
  }
  return (c, fleet) => {
    ctx = c;
    const ros = c.data.ros || {},
      links = channels(c),
      v = vision(c);
    const key = JSON.stringify(
      fleet.map((r) => [
        r.device,
        r.instance,
        r.kind,
        r.seq == null,
        valid(r.sample_ms) &&
          c.time - r.sample_ms > 3 * (r.interval_ms || 1000),
      ]),
    );
    if (key !== peerKey) {
      peerKey = key;
      peers.replaceChildren();
      for (const r of fleet) {
        const card = el("div", "peer");
        card.append(
          el("b", "", r.device),
          el("small", "", r.instance.slice(0, 14)),
          el(
            "span",
            "tag",
            r.kind === "sample"
              ? valid(r.sample_ms) &&
                c.time - r.sample_ms > 3 * (r.interval_ms || 1000)
                ? "最后采样过期"
                : "已收到遥测"
              : r.kind === "disconnected"
                ? "连接已断"
                : r.kind === "stopped"
                  ? "已停止"
                  : "已登记",
          ),
        );
        peers.append(card);
      }
      if (!fleet.length) note(peers, "此范围尚无设备接入证据");
      note(
        peers,
        "遥测连续三个采样周期未更新时显示过期。节点发现不提供主机位置，跨机 DDS 路径需另行验证。",
      );
    }
    const flags = links.filter(
      (ch) => ch.r?.timeout || ch.r?.decode_error || ch.conflicts.length,
    );
    const list = c.stale
      ? ["遥测样本已过期，检查最后接收时间"]
      : !ros.available
        ? [reasonText(ros.reason) || "缺少观察器快照，业务交付状态未知"]
        : flags.map(
            (ch) =>
              ch.topic +
              " · " +
              (ch.r?.timeout
                ? "接收超时"
                : ch.r?.decode_error
                  ? "消息解析失败"
                  : "端点 QoS 策略不匹配"),
          );
    if (ros.available && !c.stale) {
      const unseen = links
        .filter((ch) => !ch.g.publisher_count && !ch.r)
        .map((ch) => ch.topic);
      if (unseen.length)
        list.push(
          "本实例未发现 " +
            unseen.join("、") +
            "。若当前任务依赖这些输入，请核对启动项和 DDS 域。",
        );
    }
    if (!list.length) list.push("所列观测未报告接收超时或 QoS 策略冲突");
    if (JSON.stringify(list) !== issueKey) {
      issueKey = JSON.stringify(list);
      notices.replaceChildren(...list.map((v) => el("p", "note", v)));
    }
    topicList(
      links.map((ch) => [
        ch.role,
        ch.topic,
        badge(ch.status, ch.r?.timeout ? "warn" : "info"),
        (ch.g.publisher_count ?? "—") + " / " + (ch.g.subscriber_count ?? "—"),
        fmt(ch.r?.hz),
        ch.topic === v.topic
          ? fmt(v.detection_fps) + " 输出"
          : ch.topic === v.image_topic
            ? fmt(v.input_fps) + " 输入"
            : ch.topic === "/cmd_vel" &&
                valid(ros.values?.["/exploration/status"]?.command_hz)
              ? fmt(ros.values["/exploration/status"].command_hz) + " 发布计数"
              : "—",
        fmt(ch.r?.header_hz),
        ch.r?.received ? fmt(ch.r.age_s, 2) : "—",
        { text: "查看", key: ch.topic, action: () => detail(ch) },
      ]),
    );
    stages([
      ["结果话题", v.topic || "未取得新鲜的业务结果"],
      ["输入至结果就绪", evidenceValue(c, "latency")],
      [
        "队列等待 / 模型推理",
        evidenceValue(c, "wait") + " / " + evidenceValue(c, "inference"),
      ],
      ["时钟质量", ros.clock_quality?.method || "未测量"],
      ["执行器响应", "需请求与独立反馈的同一因果标识"],
    ]);
    windows(
      (c.incidents || []).flatMap((i) => {
        let types = [];
        try {
          types = JSON.parse(i.triggers || "[]")
            .map((e) => e.type)
            .filter((t) => commEvent.test(t));
        } catch {
          return [];
        }
        return types.length
          ? [
              [
                i.incident_id.slice(0, 12),
                types.join("、"),
                {
                  text: "打开故障证据",
                  action: async () => {
                    await actions.jump(
                      i.at_ms,
                      i.device,
                      i.instance,
                      "incidents",
                      i.session,
                    );
                    S.openIncident = i.incident_id;
                    actions.refresh();
                  },
                },
              ],
            ]
          : [];
      }),
    );
    eventList(
      (c.events || [])
        .filter((e) => commEvent.test(e.type))
        .map((e) => [
          clock(e.at_ms),
          e.type,
          {
            text: e.detail || "定位时刻",
            action: () => actions.jump(e.at_ms, e.device, e.instance, "events"),
          },
        ]),
    );
  };
}
