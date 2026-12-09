"""Parameterized read-only queries shared by HTTP and offline exports."""

import json


def incident_coverage(con, incident):
    first, last, count = con.execute(
        "SELECT min(id),max(id),count(*) FROM incident_records WHERE incident_id=?",
        (incident["incident_id"],),
    ).fetchone()
    trigger, last_trigger = incident["first_id"], incident["last_trigger_id"]
    times = dict(
        con.execute(
            """SELECT id,json_extract(payload,'$.receiver_mono_ms') FROM records
           WHERE session=? AND id IN (?,?,?,?)""",
            (incident["session"], first, trigger, last_trigger, last),
        )
    )

    def span(begin, end):
        a, b = times.get(begin), times.get(end)
        return b - a if a is not None and b is not None else None

    return dict(records=count, pre_ms=span(first, trigger), post_ms=span(last_trigger, last))


CLUES = {
    "process_exited": "按 PID、start_ticks 和内核状态核对退出，再查同一时刻的进程日志或 core。",
    "process_disappeared": "按 PID 与 start_ticks 确认失去的进程实例，再核对退出日志、重启和 core。",
    "cpu_high": "核对连续超阈时段的各核占用、进程和线程 CPU，定位需要进一步采样的 TID。",
    "rss_growth": "比较同一进程实例的 RSS、缺页、线程数和队列深度，区分初始化分配与持续增长。",
    "thread_high": "检查新增 TID、线程名和上下文切换，核对任务启动及收尾时刻。",
    "fd_high": "比较 FD 分类及采样年龄，检查是否有持续增长的 socket、pipe 或文件。",
    "link_lost": "核对最后心跳、RTT、样本序号、重连耗时和两端接口计数。",
    "interface_error": "比较该接口的错误、丢弃和链路状态，再核对通信对端的记录。",
    "sensor_timeout": "核对发布者、QoS、最后接收间隔、仿真时钟及同期传感器状态。",
    "vision_result_timeout": "沿输入 FPS、队列、推理耗时与输出话题定位最后仍在更新的一段。",
    "inference_error": "查阅同一时段的原始 ROS 错误日志，核对模型、NPU 状态与推理输出。",
    "task_error": "检查状态转换前后的传感器有效性、规划次数、耗时和任务结束原因。",
    "stop_feedback_missing": "对齐零速请求、随后新鲜里程计和保护输出，分别核对请求与停车反馈。",
}


def records(con, session, filters, limit=120, ascending=False):
    where = ["session=?"]
    args = [session]
    for k, expr in (
        ("device", "device=?"),
        ("from", "received_ms>=?"),
        ("to", "received_ms<=?"),
        ("kind", "kind=?"),
        ("after", "id>?"),
        ("before", "id<?"),
    ):
        if filters.get(k) not in ("", None):
            where.append(expr)
            args.append(filters[k])
    if filters.get("pid"):
        where.append("""EXISTS (SELECT 1 FROM json_each(records.payload,'$.data.processes') p
                           WHERE json_extract(p.value,'$.pid')=?)""")
        args.append(int(filters["pid"]))
    order = "ASC" if ascending else "DESC"
    sql = f"SELECT payload FROM records WHERE {' AND '.join(where)} ORDER BY id {order} LIMIT ?"
    return (row[0] for row in con.execute(sql, (*args, limit)))


def query(con, endpoint, args):
    limit = max(1, min(500, int(args.get("limit", 120))))
    if endpoint == "sessions":
        return [
            dict(r)
            for r in con.execute("SELECT * FROM sessions ORDER BY started_ms DESC LIMIT ?", (limit,))
        ]
    sid = args.get("session")
    if not sid:
        row = con.execute("SELECT id FROM sessions ORDER BY started_ms DESC LIMIT 1").fetchone()
        if not row:
            return []
        sid = row[0]
    if endpoint == "records":
        result, size = [], 0
        for payload in records(con, sid, args, limit, "after" in args):
            if size > 6 << 20:
                break
            result.append(json.loads(payload))
            size += len(payload)
        return result
    if endpoint == "devices":
        return [
            dict(r, metadata=json.loads(r["metadata"]))
            for r in con.execute(
                "SELECT * FROM devices WHERE session=? ORDER BY device,instance", (sid,)
            )
        ]
    if endpoint == "incident":
        incident = con.execute(
            "SELECT * FROM incidents WHERE session=? AND incident_id=?", (sid, args.get("id"))
        ).fetchone()
        if not incident:
            return None
        # Window records include all process/thread and business metrics. Page by record ID.
        cursor = con.execute(
            """SELECT r.payload FROM incident_records m JOIN records r
            ON r.session=m.session AND r.id=m.id WHERE m.incident_id=? AND m.id>? ORDER BY m.id LIMIT ?""",
            (incident["incident_id"], int(args.get("after", 0)), limit + 1),
        )
        members, size, more = [], 0, False
        for row in cursor:
            if size >= 6 << 20 or len(members) >= limit:
                more = True
                break
            members.append(json.loads(row[0]))
            size += len(row[0])
        return dict(
            **dict(incident),
            records=members,
            more=more,
            coverage=incident_coverage(con, incident),
            clues=list(
                dict.fromkeys(
                    CLUES[e["type"]] for e in json.loads(incident["triggers"]) if e["type"] in CLUES
                )
            ),
            artifacts=[
                dict(r)
                for r in con.execute(
                    "SELECT * FROM artifacts WHERE incident_id=?", (incident["incident_id"],)
                )
            ],
        )
    if endpoint not in {"events", "incidents", "artifacts"}:
        raise KeyError(endpoint)
    where = ["session=?"]
    params = [sid]
    for key, column, op in (
        ("device", "device", "="),
        ("from", "at_ms", ">="),
        ("to", "at_ms", "<="),
        ("level", "level", "="),
        ("pid", "pid", "="),
    ):
        if args.get(key) and (key not in ("level", "pid") or endpoint == "events"):
            where.append(column + op + "?")
            params.append(args[key])
    sql = f"SELECT * FROM {endpoint} WHERE {' AND '.join(where)} ORDER BY at_ms DESC LIMIT ?"
    return [dict(r) for r in con.execute(sql, (*params, limit))]
