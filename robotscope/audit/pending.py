"""Keep the open evidence queue keyed by ledger ID, never infer success from coverage."""

from base import table

NEXT = {
    "system": "同步读取 /proc/stat、meminfo、相应 sysfs 及在线核心集合，区分首读和缺项。",
    "hardware": "同时保存驱动原始值与采样权限，分别核对忙闲、热区和缺失路径。",
    "process": "封存相同 PID、start_ticks 的 procfs 快照及实际采样间隔，复核进程选区与生命周期。",
    "thread": "对照 TID 与启动标识下的 stat、status、schedstat 和采集开关。",
    "transport": "同接口比对 /proc/net/dev 计数、单调间隔、回环选择和收发记录。",
    "agent": "用独立接收日志、Agent 自身进程和状态变化核对操作时间与缺测处理。",
    "observer": "隔离域同时记录端点、订阅回调和源信息，覆盖断流与恢复。涉及实车状态须有独立反馈。",
    "ros": "在两个独立且已同步的端上保存同一消息的发布、到达、回调时间和误差界。",
    "actuation": "需要同一因果编号、指令和独立反馈。仅凭命令或仿真不得判真实停车。",
    "vision": "保存完整输入、成功和丢弃账本以及帧号、阶段跨度、配置，按同一帧重算。",
    "mission": "对照同任务的原图、语义时间戳、拓扑和原始轨迹。计入空间准确性还需独立真值。",
    "planning": "保留任务与规划调用编号、起止、路径和到达反馈，区分规划成功与执行结果。",
    "control": "同一控制实例记录释放、目标周期、实际起止和绝对截止，覆盖正负误差。",
    "latency": "用具备所需阶段和预算的同一会话，将原始跨度、监控计数、单调时间和页面选区逐项对齐。",
    "tracing": "独立记录生产、发送和服务接收计数，含队列溢出、丢弃与数据库提交时刻。",
    "lab": "提供同实验两侧原始记录、运行配置和重复次数，重新计算分母与选区。",
    "settings": "核对当前服务、归档配置与脱敏白名单，分别测试字段存在、删除和关闭。",
    "history": "用已封存样本按设备、会话、范围和翻页独立查询，与每个可见值或图元对照。",
    "reports": "用可公开资产清单比对目录与下载内容，校验缺失时的说明。",
    "collection": "取得同一会话真实采集清单与文件元数据，核对录制和只读模式。",
    "event": "用当前光标、时间范围与级别查询 events，独立核对排序、合并与原始成员。",
    "incident": "使用带事件和产物的私有只读副本，对照成员 SQL 与未公开、未采集、无事件三种状态。",
}


def write_pending(ledger):
    result = []
    for r in ledger:
        if r["状态"] != "BLOCKED":
            continue
        if r["ID"].startswith("ui."):
            gap = (
                "无首行或图形未核"
                if r["前端值"] == "无首行或图形"
                else "有显示，缺同口径独立判断"
            )
        elif r["ID"].startswith("raw."):
            gap = "原始路径未获独立参照"
        else:
            gap = "注册或专项未获独立参照"
        result.append(
            [
                r["ID"],
                r["模块"],
                r["指标"],
                r["链路"],
                r["状态"],
                gap,
                r["前端值"],
                r["证据"],
                NEXT[r["链路"]],
            ]
        )
    table(
        "pending",
        "ID 模块 指标 链路 状态 缺口 展示或边界 已有线索 该链路所需证据",
        result,
    )
    return len(result)
