"""Localized catalogue annotations shared by the Dashboard and exported reports."""

NAMES = dict(
    threads="线程总数",
    processes="监控进程数",
    fd="文件描述符总数",
    reconnects="遥测重连次数",
    cpu_pct="CPU 使用率",
    mem_pct="内存使用率",
    mem_available="可用内存",
    mem_used="已用内存",
    cpu_psi="CPU 压力",
    memory_psi="内存压力",
    io_psi="I/O 压力",
    gpu_pct="GPU 负载",
    npu_pct="NPU 平均核心负载",
    temperature="最高温度",
    runqueue_ms="累计运行队列等待",
    runtime_ms="累计线程执行时间",
    context_switches="上下文切换",
    migrations="CPU 迁移",
    faults="缺页",
    collect_ms="采集耗时",
    jitter_ms="周期误差",
    queue_dropped="队列丢弃",
    rss="常驻内存",
    rtt_ms="遥测心跳往返时间",
    rx_Bps="非回环接收速率",
    tx_Bps="非回环发送速率",
    callback_ms="观察器回调耗时",
    interval_ms="消息到达间隔",
    data_age_ms="消息数据龄期",
    callback_wait_ms="回调等待",
    publish_to_receive_ms="发布至回调",
    prepare_to_callback_ms="序列化前至回调",
    sequence_gap="业务序列缺口",
    backlog="队列积压",
    hz="接收频率",
    queue_wait_ms="图像排队等待",
    decode_ms="图像解码",
    preprocess_ms="预处理",
    inference_ms="模型推理调用",
    postprocess_ms="后处理与非极大值抑制",
    tracking_ms="目标跟踪",
    fusion_ms="多帧语义融合",
    serialization_ms="结果序列化",
    publish_ms="发布调用",
    local_e2e_ms="视觉端到端时延",
    jpeg_ms="JPEG 编码",
    preview_publish_ms="预览消息发布",
    latest_age_ms="发布完成时帧龄",
    frame_drop_rate="本地丢帧率",
    deadline_miss_rate="截止期违约率",
    preprocess_share="预处理占比",
    inference_share="推理调用占比",
    postprocess_share="后处理占比",
    overwrites="图像覆盖数",
    queue_length="等待队列长度",
    fps="输出帧率",
    sensor_wait_ms="传感器对齐等待",
    execution_ms="执行耗时",
    map_update_ms="地图更新",
    inflation_ms="栅格证据与足迹膨胀更新",
    goal_selection_ms="目标选择",
    astar_ms="A* 搜索",
    path_generation_ms="路径生成与简化",
    replan_wait_ms="重新规划等待",
    lock_wait_ms="获取锁耗时",
    success="规划成功率",
    nodes="搜索展开节点",
    retries="重试次数",
    path_length="路径长度",
    target_period_ms="目标周期",
    period_ms="实际控制周期",
    scheduling_delay_ms="调度延迟",
    sensor_age_ms="扫描数据龄期",
    response_ms="响应时间",
    max_observed_ms="最大观测执行时间",
    deadline_miss_count="超期次数",
    consecutive_misses="连续超期次数",
    command_to_feedback_ms="命令至首次反馈",
    obstacle_to_stop_ms="障碍事件至确认停车",
    brake_decision_to_command_ms="制动决策至发布返回",
    command_to_zero_velocity_ms="命令至持续零速确认",
    processing_ms="服务端处理耗时",
    write_ms="数据库事务耗时",
    dropped="追踪事件丢失",
    depth="追踪缓冲区占用",
    drop_rate="追踪事件丢失率",
    worker_ms="规划工作线程",
    distance_field_ms="距离场搜索",
    lock_busy="规划锁竞争",
    sensor_stale="传感器过期",
    execution_overrun="执行超过周期预算",
    period_overrun="周期拉长",
    deadline_miss="截止期违约",
)
SOURCES = dict(
    agent="采集端",
    procfs="Linux 进程文件系统",
    observer="ROS 2 观察器",
    vision_node="视觉工作线程",
    exploration="自主探索节点",
    feedback="关联命令与反馈",
    server="监控服务端",
)
FORMULAS = {
    "hardware.npu_pct": "同一次 RKNPU 分核读数之和 / 全部核心数量。缺核不算均值，驱动忙碌率不代表理论 MAC 算力利用率",
    "process.threads": "汇总当前监控进程可见的线程数",
    "process.processes": "统计当前快照中的监控进程实例",
    "process.fd": "汇总当前监控进程可读取的文件描述符数量",
    "process.cpu_pct": "进程消耗 CPU 时间增量 / 墙钟时间增量 × 100%，单核为 100%",
    "agent.cpu_pct": "采集进程消耗 CPU 时间增量 / 墙钟时间增量 × 100%，单核为 100%",
    "agent.jitter_ms": "采集线程实际唤醒时间与计划时刻的差值",
    "agent.collect_ms": "所有采集器返回时刻 − 本轮开始时刻",
    "transport.rx_Bps": "可见的非回环接口接收字节增量合计 / 采样秒数",
    "transport.tx_Bps": "可见的非回环接口发送字节增量合计 / 采样秒数",
    "ros.interval_ms": "本次回调到达时刻 − 上次同话题到达时刻",
    "vision.queue_wait_ms": "本帧解码开始 − 本机回调到达，含工作线程限速",
    "vision.local_e2e_ms": "本帧 ROS 发布返回 − 本机图像回调到达",
    "system.cpu_pct": "100 × (总节拍增量 − 空闲增量) / 总节拍增量",
    "system.mem_pct": "100 × (总量 − 可用量) / 总量",
    "hardware.temperature": "所有可读温区摄氏度的最大值",
    "transport.rtt_ms": "收到 Pong − 发送 Ping，不能换算 DDS 单向时间",
    "control.jitter_ms": "实际控制周期 − 配置目标周期，保留正负号",
    "control.period_ms": "本回调开始 − 上次回调开始",
    "control.target_period_ms": "1000 / 配置的控制频率（Hz）",
    "control.response_ms": "完成时刻 − 预期释放时刻",
    "control.scheduling_delay_ms": "实际开始 − 预期释放，缺少释放时戳时不可测",
    "control.deadline_miss": "完成时刻严格晚于绝对截止时刻",
    "control.deadline_miss_rate": "截止期违约次数 / 已知截止期的周期数",
    "vision.inference_ms": "同步后端返回 − 调用开始，含驱动开销，不能单独代表 NPU 执行",
    "vision.frame_drop_rate": "本地已记录丢弃数 /（已处理数 + 已记录丢弃数）",
    "vision.fps": "(输出帧数 − 1) / 首尾完成时刻差（秒）",
    "ros.jitter_ms": "最新到达间隔 − 最近连续间隔均值",
    "ros.publish_to_receive_ms": "同消息回调开始 − 发布开始，跨机仅允许双端校时后的估计",
    "ros.data_age_ms": "同一仿真时间域的最近时钟读数 − 消息源戳",
    "tracing.drop_rate": "生产端累计丢失数 /（收到的事件数 + 生产端累计丢失数）",
    "planning.success": "成功规划次数 / 已观测规划次数",
}
GUIDANCE = {
    "vision": (
        "输入积压或推理调用变慢",
        "单槽队列、解码、后端及跟踪",
        "先对照正常帧，再单独测试缓冲策略和图像拷贝",
    ),
    "ros": (
        "频率变化、回调排队或时钟漂移",
        "发布者、订阅者、QoS 和时钟",
        "核对同步误差，分别测回调和传输",
    ),
    "planning": (
        "地图扩展或搜索量增加",
        "地图尺寸、展开节点、路径与重试",
        "按相同任务和地图对照搜索耗时",
    ),
    "control": (
        "锁竞争、传感器过期或负载变化",
        "控制线程、规划工作线程和传感器",
        "先核对重叠区间，再在隔离环境复现",
    ),
    "actuation": (
        "反馈不连续或制动过程变长",
        "命令标识、速度阈值与保持时间",
        "核查同一命令的反馈和环境类别",
    ),
    "tracing": ("突发写入或缓冲积压", "采集端、传输与数据库队列", "对比不同采样档位和批量大小"),
}


def describe(mid, row):
    ns, key = mid.split(".")
    name = NAMES[key]
    if mid == "ros.jitter_ms":
        name = "消息间隔抖动"
    if mid == "agent.jitter_ms":
        name = "采样唤醒偏差"
    if key == "execution_ms":
        name = ("控制" if ns == "control" else "规划") + name
    formula = FORMULAS.get(mid)
    if not formula:
        if key.endswith("_share"):
            formula = "同帧该阶段耗时 / 本帧端到端耗时"
        elif key in ("runtime_ms", "runqueue_ms"):
            formula = "内核累计纳秒数 / 10⁶，不能解释成单次唤醒时延"
        elif row["type"] == "duration":
            formula = "同一时钟域的结束时间减起始时间，纳秒换算为毫秒"
        else:
            formula = "读取来源的有效观测值，按窗口汇总，缺测不补零"
    reason, module, action = GUIDANCE.get(
        ns, ("资源争用或采样中断", "设备状态、进程及线程", "对照同工作负载的历史区间和采集覆盖")
    )
    row.update(
        name_zh=name,
        source_zh=SOURCES[row["source"]],
        formula=formula,
        cause=reason,
        module=module,
        advice=action,
    )
