#!/usr/bin/env python3
import argparse
import csv
import json
import sys
from contextlib import closing, nullcontext
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "server"))
from history import read_db
from query import query, records


def main():
    p = argparse.ArgumentParser(description="Export a read-only SQLite snapshot")
    p.add_argument("--db", type=Path, default=ROOT / "data/history.sqlite")
    p.add_argument("--session")
    p.add_argument("--device")
    p.add_argument("--instance")
    p.add_argument("--pid", type=int)
    p.add_argument("--from-ms", type=int)
    p.add_argument("--to-ms", type=int)
    p.add_argument("--format", choices=["json", "csv", "report"], default="report")
    p.add_argument("--output", type=Path)
    args = p.parse_args()
    filters = dict(device=args.device, instance=args.instance, pid=args.pid)
    filters.update({"from": args.from_ms, "to": args.to_ms})
    with closing(read_db(args.db)) as con:
        con.execute("BEGIN")
        session = (
            con.execute("SELECT * FROM sessions WHERE id=?", (args.session,)).fetchone()
            if args.session
            else con.execute("SELECT * FROM sessions ORDER BY started_ms DESC LIMIT 1").fetchone()
        )
        if not session:
            p.error("no matching session")
        with (
            args.output.open("x", encoding="utf-8", newline="")
            if args.output
            else nullcontext(sys.stdout)
        ) as out:
            rows = records(con, session["id"], filters, -1, True)
            if args.format == "json":
                out.write("[")
                for i, row in enumerate(rows):
                    out.write((",\n" if i else "") + row)
                out.write("]\n")
            elif args.format == "csv":
                writer = csv.writer(out)
                writer.writerow(
                    [
                        "session",
                        "id",
                        "device",
                        "instance",
                        "seq",
                        "kind",
                        "received_ms",
                        "wall_ms",
                        "mono_ms",
                        "cpu_pct",
                        "mem_available",
                        "payload_json",
                    ]
                )
                for row in rows:
                    r = json.loads(row)
                    d = r.get("data", {})
                    s = d.get("system") or {}
                    writer.writerow(
                        [
                            *(
                                r.get(k)
                                for k in (
                                    "session",
                                    "id",
                                    "device",
                                    "instance",
                                    "seq",
                                    "kind",
                                    "received_ms",
                                )
                            ),
                            d.get("wall_ms"),
                            d.get("mono_ms"),
                            s.get("cpu_pct"),
                            s.get("mem_available"),
                            row,
                        ]
                    )
            else:
                states = {
                    "running": "运行中",
                    "stopped": "已停止",
                    "interrupted": "意外中断",
                    "signal": "收到停止信号",
                    "complete": "已封存",
                    "open": "采集中",
                    "partial": "部分覆盖",
                }
                print("# RobotScope 运行报告\n", file=out)
                print(
                    f"会话 `{session['id']}`，状态 {states.get(session['state'], session['state'])}，结束原因 {states.get(session['reason'], session['reason']) or '待记录'}。\n",
                    file=out,
                )
                stats = {}
                for row in rows:
                    r = json.loads(row)
                    if r["kind"] != "sample":
                        continue
                    dev = stats.setdefault((r["device"], r.get("instance")), [0, 0, 0.0, None])
                    cpu = (r["data"].get("system") or {}).get("cpu_pct")
                    dev[0] += 1
                    if cpu is not None:
                        dev[1] += 1
                        dev[2] += cpu
                    dropped = (r["data"].get("agent") or {}).get("queue_dropped")
                    if dropped is not None:
                        dev[3] = dropped if dev[3] is None else max(dev[3], dropped)
                print(
                    "| 设备 | Agent 实例 | 样本数 | CPU 均值 (%) | Agent 累计队列丢弃峰值 |\n|---|---|---:|---:|---:|",
                    file=out,
                )
                for (name, instance), (count, n, total, drops) in stats.items():
                    mean = f"{total / n:.2f}" if n else "暂无有效样本"
                    print(
                        f"| {name} | {instance} | {count} | {mean} | {drops if drops is not None else '—'} |",
                        file=out,
                    )
                print("\n## 故障时间线\n", file=out)
                for i in query(con, "incidents", dict(session=session["id"], **filters, limit=500)):
                    print(
                        f"- {i['at_ms']} · {i['device']} · {i['incident_id']} · {states.get(i['state'], i['state'])} · "
                        + ", ".join(x["type"] for x in json.loads(i["triggers"])),
                        file=out,
                    )


if __name__ == "__main__":
    main()
