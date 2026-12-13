"""Parameterized read-only queries shared by HTTP and offline exports."""

import json
from quality import qualified
import sqlite3
from alerts import TYPES

from distributions import distribution
from observations import (
    incident_bounds,
    incident_focus,
    window_gaps,
    lifecycles,
    latest,
    sample_coverage,
    scope,
    statistics,
    timeline,
    window,
)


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
    **{
        k: "核对" + v[1] + "的阈值、关联链路及同一时间窗内的 CPU、队列、线程和时钟证据。"
        for k, v in TYPES.items()
    },
    "process_exited": "按 PID、start_ticks 和内核状态核对退出，再查同一时刻的进程日志或 core。",
    "process_disappeared": "按 PID 与 start_ticks 确认失去的进程实例，再核对退出日志、重启和 core。",
    "qos_incompatible": "对照直接发现的发布与订阅端点，逐对核查可靠性、持久性、类型与实际接收记录。",
    "business_rule_active": "复核记录内的业务测量、持续时间、恢复门限、工作负载配置和同一话题的业务会话。",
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
        ("instance", "instance=?"),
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
    return (
        json.dumps(qualified(json.loads(row[0])), ensure_ascii=False, separators=(",", ":"))
        if '"npu"' in row[0]
        else row[0]
        for row in con.execute(sql, (*args, limit))
    )


def empty_result(endpoint):
    if endpoint == "lifecycles":
        return dict(items=[], truncated=False)
    if endpoint == "timeline":
        return dict(first=None, last=None, samples=0, bins=[], gaps=[], gap_count=0, windows=[])
    if endpoint == "window":
        return dict(records=[], more_before=False, more_after=False)
    return None if endpoint == "incident" else []


def query(con, endpoint, args):
    try:
        return _query(con, endpoint, args)
    except sqlite3.OperationalError as exc:
        if (
            "no such table" not in str(exc)
            or con.execute("SELECT 1 FROM sqlite_master WHERE type='table' LIMIT 1").fetchone()
        ):
            raise
        return empty_result(endpoint)


def _query(con, endpoint, args):
    limit = max(1, min(500, int(args.get("limit", 120))))
    if endpoint == "sessions":
        predicate, params = "", []
        if args.get("before_ms") and args.get("before_id"):
            predicate = "WHERE (started_ms,id)<(?,?)"
            params = [int(args["before_ms"]), args["before_id"]]
        items = [
            dict(r)
            for r in con.execute(
                f"SELECT * FROM sessions {predicate} ORDER BY started_ms DESC,id DESC LIMIT ?",
                (*params, limit),
            )
        ]
        if args.get("stats") == "1":
            for item in items:
                sid = (item["id"],)
                totals = con.execute(
                    """SELECT count(*), min(received_ms),max(received_ms)
                    FROM records WHERE session=? AND kind='sample'""",
                    sid,
                ).fetchone()
                item.update(
                    samples=totals[0],
                    first=totals[1],
                    last=totals[2],
                    devices=con.execute(
                        "SELECT count(DISTINCT device) FROM devices WHERE session=?", sid
                    ).fetchone()[0],
                    warnings=con.execute(
                        "SELECT count(*) FROM events WHERE session=? AND level='WARN'", sid
                    ).fetchone()[0],
                    incidents=con.execute(
                        "SELECT count(*) FROM incidents WHERE session=?", sid
                    ).fetchone()[0],
                )
        return items
    sid = args.get("session")
    if not sid:
        row = con.execute("SELECT id FROM sessions ORDER BY started_ms DESC LIMIT 1").fetchone()
        if not row:
            return empty_result(endpoint)
        sid = row[0]
    if endpoint in ("window", "timeline", "latest"):
        return {"window": window, "timeline": timeline, "latest": latest}[endpoint](con, sid, args)
    if endpoint == "distribution":
        return distribution(con, sid, args)
    if endpoint == "lifecycles":
        return lifecycles(con, sid, args)
    if endpoint in ("summary", "trends"):
        return statistics(con, sid, args, endpoint == "trends")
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
            members.append(qualified(json.loads(row[0])))
            size += len(row[0])
        trigger = con.execute(
            "SELECT json_extract(payload,'$.window_config_ms') FROM records WHERE session=? AND id=?",
            (sid, incident["first_id"]),
        ).fetchone()
        return dict(
            configured_window_ms=json.loads(trigger[0]) if trigger and trigger[0] else None,
            **dict(incident),
            records=members,
            **(
                {"focus_records": incident_focus(con, incident)}
                if args.get("focus") == "1"
                else {}
            ),
            more=more,
            coverage=incident_coverage(con, incident),
            sample_coverage=sample_coverage(con, incident),
            gaps=window_gaps(con, incident),
            **incident_bounds(con, incident),
            clues=list(
                dict.fromkeys(
                    CLUES[e["type"]]
                    for e in json.loads(incident["triggers"])
                    if e["type"] in CLUES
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
    if endpoint == "events":
        where, params = scope(sid, args)
        for field in ("level", "pid", "type"):
            if args.get(field):
                where += f" AND e.{field}=?"
                params.append(args[field])
        if args.get("text"):
            where += " AND (instr(lower(e.detail),lower(?)) OR instr(lower(e.type),lower(?)))"
            params.extend([args["text"][:256]] * 2)
        asc = args.get("order") == "asc"
        direction = "ASC" if asc else "DESC"
        if "cursor_id" in args:
            op = ">" if asc else "<"
            where += f" AND (e.at_ms,e.id,e.ordinal){op}(?,?,?)"
            params.extend(int(args[k]) for k in ("cursor_ms", "cursor_id", "cursor_ordinal"))
        sql = f"""SELECT e.*,r.instance,json_extract(r.payload,'$.events['||e.ordinal||'].trace_id') trace_id,json_extract(r.payload,'$.events['||e.ordinal||'].span_id') span_id FROM events e JOIN records r ON r.session=e.session AND r.id=e.id
            WHERE {where} ORDER BY e.at_ms {direction},e.id {direction},e.ordinal {direction} LIMIT ?"""
        return [dict(r) for r in con.execute(sql, (*params, limit))]
    criteria = dict(args)
    if endpoint == "artifacts":
        criteria.pop("instance", None)
    where, params = scope(sid, criteria, "i", "at_ms")
    if endpoint == "artifacts" and args.get("instance"):
        where += " AND EXISTS (SELECT 1 FROM incidents c WHERE c.incident_id=i.incident_id AND c.instance=?)"
        params.append(args["instance"])
    sql = f"SELECT i.* FROM {endpoint} i WHERE {where} ORDER BY at_ms DESC LIMIT ?"
    rows = [dict(r) for r in con.execute(sql, (*params, limit))]
    if endpoint == "incidents" and args.get("context") == "1":
        for row in rows:
            row.update(
                coverage=incident_coverage(con, row),
                sample_coverage=sample_coverage(con, row),
                **incident_bounds(con, row),
            )
            row["archives"] = con.execute(
                "SELECT count(*) FROM artifacts WHERE incident_id=?", (row["incident_id"],)
            ).fetchone()[0]
    return rows
