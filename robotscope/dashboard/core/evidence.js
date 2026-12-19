import { fmt, valid, interfaceRate } from "./metrics.js";

export const roles = [
  ["相机", "/camera/image_raw", "/robot_vision/camera/compressed"],
  ["激光雷达", "/scan"],
  ["IMU", "/imu"],
  ["里程计", "/odom", "/exploration/imu_odom"],
  [
    "视觉结果",
    "/robot_vision/results",
    "/vision/performance",
    "/exploration/semantic_detections",
  ],
  [
    "导航与探索",
    "/exploration/status",
    "/pose",
    "/exploration/trajectory",
    "/exploration/map",
    "/exploration/global_path",
    "/exploration/target",
    "/vision/status",
  ],
  ["控制请求与反馈", "/cmd_vel", "/sim/cmd_vel_safe"],
];
export function qosConflict(pub, sub) {
  if (pub.reliability === "BEST_EFFORT" && sub.reliability === "RELIABLE")
    return "可靠性";
  if (pub.durability === "VOLATILE" && sub.durability === "TRANSIENT_LOCAL")
    return "持久性";
  return "";
}
export function channels(c) {
  const ros = c.data?.ros || {},
    graph = ros.graph?.topics || {},
    rates = ros.rates || {};
  const rows = [];
  for (const [role, ...known] of roles) {
    const extra =
      role === "相机"
        ? Object.keys(graph).filter((t) =>
            graph[t].types?.some(
              (v) => v.endsWith("/Image") || v.endsWith("/CompressedImage"),
            ),
          )
        : [];
    let topics = [...new Set([...known, ...extra])].filter(
      (t) => graph[t] || rates[t],
    );
    if (!topics.length) topics = [known[0]];
    for (const topic of topics) {
      const g = graph[topic] || {},
        r = rates[topic],
        conflicts = [];
      for (const p of g.publishers || [])
        for (const s of g.subscribers || []) {
          const field = qosConflict(p, s);
          if (field) conflicts.push(p.node + " → " + s.node + " · " + field);
        }
      const aged =
        valid(r?.age_s) && valid(ros.timeout_s) && r.age_s > ros.timeout_s;
      const status = c.stale
        ? "样本已过期"
        : !ros.available
          ? "缺少观察器快照"
          : r?.timeout
            ? "观察器接收超时"
            : r?.decode_error
              ? "已接收，载荷解析失败"
              : r?.received > 0 && aged
                ? "已接收过，近期未更新"
                : r?.received > 0
                  ? "已接收"
                  : r
                    ? "等待首条消息"
                    : g.publisher_count
                      ? "仅发现端点"
                      : "本次未发现发布者";
      rows.push({ role, topic, g, r, conflicts, status });
    }
  }
  return rows;
}
export function vision(c) {
  if (c.stale || !c.data?.ros?.available) return {};
  const ros = c.data.ros;
  for (const t of roles[4].slice(1)) {
    if (
      ros.vision?.[t] &&
      !ros.rates?.[t]?.timeout &&
      !(
        valid(ros.rates?.[t]?.age_s) &&
        valid(ros.timeout_s) &&
        ros.rates[t].age_s > ros.timeout_s
      )
    )
      return { ...ros.vision[t], topic: t };
  }
  return {};
}
// Explanations follow the measurement at its source. A missing observation stays unknown.
export const measures = {
  input: [
    "相机输入",
    "input_fps",
    "FPS",
    "视觉节点单槽前最近至多 32 次回调的间隔倒数。包含上游发布与送达影响。",
  ],
  output: [
    "视觉输出",
    "detection_fps",
    "FPS",
    "推理工作线程滚动完成数除以单调时间跨度。也受 max_fps 和输入节奏影响。",
  ],
  inference: [
    "模型推理",
    "inference_ms",
    "ms",
    "检测器记录的本帧模型执行时长。对照同模型、分辨率、后端的基准。",
  ],
  p95: [
    "推理 P95",
    "inference_p95_ms",
    "ms",
    "观察器在同一结果话题最近至多 120 个有效耗时中取第 95 百分位。",
  ],
  queue: [
    "视觉待处理帧",
    "queue_length",
    "帧",
    "业务进程最近帧槽的占用（0 或 1）。单次占用无法判定持续积压。",
  ],
  wait: [
    "入队至开始解码",
    "queue_wait_ms",
    "ms",
    "视觉节点同一单调时钟下，开始解码减去该帧本地到达时间。",
  ],
  dropped: [
    "视觉累计跳帧",
    "local_dropped",
    "帧",
    "进程报告槽覆盖和过期跳帧的累计值。时间段增量需要同一业务会话和连续计数。",
  ],
  latency: [
    "本机输入至结果",
    "local_arrival_to_result_ms",
    "ms",
    "同一视觉进程从输入回调至结果准备好的单调时间。曝光、跨主机传输、执行器反馈未纳入。",
  ],
  cpu: [
    "系统 CPU",
    "cpu",
    "%",
    "/proc/stat 两次有效采样的非空闲时间占比，分母为整机。查看单核占用与匹配进程才能辅助判断资源竞争。",
  ],
  rss: [
    "匹配进程最大 RSS",
    "rss",
    "MiB",
    "/proc/PID/stat 的驻留页数乘页大小。对照同一 start_ticks 的趋势、可用内存和任务阶段。",
  ],
  proc: [
    "匹配进程最高 CPU",
    "proc",
    "% 单核",
    "/proc/PID/stat 中用户态与内核态 CPU 时间增量除以同一实例的经过时间。100% 相当于占满一核，多线程可超过 100%。",
  ],
  mem: [
    "系统可用内存",
    "mem",
    "MiB",
    "/proc/meminfo 的 MemAvailable 除以 2²⁰，包含可回收部分。结合 RSS 增量和业务负载判断资源压力。",
  ],
  thread: [
    "单进程最多线程",
    "thread",
    "条",
    "来自 /proc/PID/task 的实际 TID。线程采集有预算，使用同一 PID、start_ticks 与 TID 复查热点。",
  ],
  fd: [
    "单进程最多 FD",
    "fd",
    "个",
    "定期读取 /proc/PID/fd，快照可能沿用最近一次分类。与同进程已有连接和增长趋势比较。",
  ],
  temp: [
    "温区最高读数",
    "temp",
    "°C",
    "取采样到的驱动温区中最高的摄氏温度。控制策略、温区映射和频率变化决定是否存在降频。",
  ],
  progress: [
    "阶段与里程",
    "progress",
    "m",
    "探索状态节点累计的行驶距离。需在同一任务、运动阶段和源时钟内看增量，等待或返航应分别判断。",
  ],
  cmd: [
    "指令发布计数",
    "cmd",
    "条",
    "探索状态中 commands_published 是发布循环计数。它不记录接收端执行情况，需对照 /cmd_vel、保护输出与独立反馈。",
  ],
  npu: [
    "NPU 平均核心负载",
    "npu",
    "%",
    "RKNPU 分核忙碌率的完整均值。缺少分核证据时不可用，不能以频率或推理时间推断。",
  ],
  rx: [
    "接口收发",
    "rx",
    "B/s",
    "同名接口连续字节计数差除以设备单调时间。默认排除 lo，虚拟接口与桥接仍可能重复。",
  ],
  rtt: [
    "遥测心跳往返",
    "rtt_ms",
    "ms",
    "Agent 发送心跳至收到 Receiver 的 Pong。只反映该 TCP 连接的双向观测。",
  ],
  jitter: [
    "采样调度抖动",
    "jitter_ms",
    "ms",
    "Agent 采样实际唤醒与计划唤醒的偏差。排查本机调度延迟需对照 CPU 和线程。",
  ],
  transport: [
    "Agent 遥测队列",
    "queue_depth",
    "条",
    "Agent 待发送的有界遥测记录数。分别检查本队列丢弃、DDS 报告及视觉单槽。",
  ],
  topic: [
    "Topic 接收频率",
    "hz",
    "Hz",
    "观察器最近最多 32 次接收的 (N−1)/单调时间跨度。消息头频率属于源时钟，真实发布端频率需单独埋点。",
  ],
  age: [
    "距最后接收",
    "age_s",
    "秒",
    "快照时刻减最后一次回调的本机单调时间。超时依据记录的观察器配置。",
  ],
};
// Each scenario is a guide, never a diagnosis inferred from its title.
export const scenarios = {
  input: [
    "视觉输入帧率下降",
    ["input", "output", "topic"],
    "检查相机发布端、接收端点及视觉 input_fps。",
    "若相机头部节奏稳定且回调变慢，优先查传输和回调调度。",
    "相机自身降频、网络与解码线程竞争需要发布端独立测量。",
    "network",
  ],
  output: [
    "视觉输出帧率下降",
    ["input", "output", "wait", "inference"],
    "对齐同一结果话题的输入/输出 FPS、限帧配置与推理趋势。",
    "输入稳定可降低上游停发的优先级，先查限帧和本地排队。",
    "不同模型、场景与阶段的 FPS 无法直接归因。",
    "vision",
  ],
  inference: [
    "推理延迟升高",
    ["inference", "p95", "npu", "cpu"],
    "对照相同模型和输入尺寸的历史阶段、NPU 负载与进程竞争。",
    "推理时间平稳时，优先查解码、排队和发布。",
    "驱动负载单点无法确定模型瓶颈。",
    "vision",
  ],
  camera: [
    "相机数据中断",
    ["input", "age", "topic"],
    "检查相机图端点、视觉最后输入和可选相机预览的曝光戳。",
    "已有同一相机的新曝光帧可降低完全停发的怀疑。",
    "只有图发现时无法确认相机在发帧。",
    "network",
  ],
  scan: [
    "激光雷达中断",
    ["topic", "age"],
    "检查 /scan 的接收时间、超时/恢复事件及实际扫描。",
    "已接收更新扫描可以排除该观察点在该时刻完全断流。",
    "物理雷达、桥接、QoS 与观察器停顿仍需独立检查。",
    "robot",
  ],
  imu: [
    "IMU 或里程计过期",
    ["topic", "age"],
    "并列检查 /imu、/odom、融合里程计和 TF 的源戳与接收龄期。",
    "轮速仍更新而融合失新时，应先检查融合输入与变换。",
    "时钟重置、融合节点或传输原因尚需核实。",
    "robot",
  ],
  qos: [
    "节点发现与 QoS 配对",
    ["topic", "age"],
    "核对每对端点的消息类型、可靠性和持久性，以及观察器所在 DDS 域。",
    "观察器收到了数据只证明到该观察器的路径可用。",
    "发现图不能证明所有订阅者交付，其他策略及 DDS 日志需另查。",
    "network",
  ],
  peer: [
    "PC 与板端断连",
    ["rtt", "transport", "rx"],
    "按设备实例对照连接/断连事件、最后一次接收和非回环接口。",
    "同一时刻其他实例持续送达可降低整个 Server 停机的可能。",
    "单个 Agent 消失不能区分进程停止、无线中断或电源问题。",
    "network",
  ],
  task: [
    "自主探索任务停滞",
    ["progress", "age", "cpu", "topic"],
    "检查探索状态、距离、规划次数、目标、里程计与制动反馈。",
    "等待、返航或任务完成可能符合状态机预期。",
    "判断无进展需要同阶段连续样本和任务配置。",
    "exploration",
  ],
  control: [
    "控制指令通信中断",
    ["cmd", "topic", "age"],
    "核对请求、保护输出端点以及 commands_published 的实际变化。",
    "发布计数连续增长可降低发布循环停滞的可能。",
    "指令送达、底盘执行与物理停车需要独立反馈。",
    "network",
  ],
  resource: [
    "系统资源竞争",
    ["proc", "cpu", "rss", "mem", "thread", "fd", "temp", "npu", "p95"],
    "按同一进程启动实例定位 CPU、RSS、线程与推理延迟的共同变化。",
    "若 CPU 有余量，仍要检查单核热点、等待与任务限帧。",
    "RSS 增长本身不能证实泄漏；需要堆或长期同负载证据。",
    "process",
  ],
  backlog: [
    "推理队列积压",
    ["queue", "wait", "dropped", "input", "output"],
    "比较同一视觉会话的槽占用、等待和累计跳帧增量。",
    "视觉槽空且等待平稳时，优先查输入、限帧和模型耗时。",
    "累计跳帧不代表当前仍在积压。",
    "vision",
  ],
  response: [
    "机器人端到端响应延迟异常",
    ["latency", "wait", "rtt"],
    "优先检查同主机输入至结果，再查控制反馈与源时间基准。",
    "局部视觉处理正常只能降低该片段的怀疑。",
    "缺少端到端关联序号、同步误差及执行反馈时，全链路延迟未知。",
    "network",
  ],
};
export function quantity(c, key) {
  if (c.stale) return null;
  const d = c.data || {},
    v = vision(c),
    a = d.agent || {};
  if (key === "cpu") return d.system?.cpu_pct;
  if (key === "rss") {
    const p = (d.processes || []).map((i) => i.rss).filter(valid);
    return p.length ? Math.max(...p) / 1048576 : null;
  }
  if (key === "mem")
    return valid(d.system?.mem_available)
      ? d.system.mem_available / 1048576
      : null;
  const maxima = (items) => {
    const xs = items.filter(valid);
    return xs.length ? Math.max(...xs) : null;
  };
  if (key === "proc") return maxima((d.processes || []).map((p) => p.cpu_pct));
  if (key === "thread")
    return maxima((d.processes || []).map((p) => p.threads));
  if (key === "fd") return maxima((d.processes || []).map((p) => p.fd?.count));
  if (key === "temp")
    return maxima((d.hardware?.temperatures || []).map((t) => t.celsius));
  if (key === "progress" || key === "cmd") {
    const ros = d.ros;
    return ros?.available && !ros.rates?.["/exploration/status"]?.timeout
      ? ros.values?.["/exploration/status"]?.[
          key === "cmd" ? "commands_published" : "distance_m"
        ]
      : null;
  }
  if (key === "npu") return d.hardware?.npu?.load_pct;
  if (key === "rx") return interfaceRate(d.network?.interfaces, "rx");
  return v[measures[key][1]] ?? a[measures[key][1]] ?? null;
}
export function evidenceValue(c, k) {
  const m = measures[k];
  const v = quantity(c, k);
  return valid(v) ? fmt(v, 2) + " " + m[2] : "未取得有效读数";
}
