"""Corroborate private captures against public aggregates, process clock and incident API."""

import json
import statistics
from collections import defaultdict
from pathlib import Path

from board_check import WORK, read, save, table

# isort: split
from base import digest, rows
from service import api, service


def main():
    captures = []
    windows = []
    sensors = []
    output = None
    facts = {}
    for folder in ["vision-run", "stability", "stability-full", "stability-render", "short/on"]:
        db = WORK / folder / ("history.sqlite" if "/" in folder else "live.sqlite")
        with read(db) as c:
            records = [
                json.loads(r[0])
                for r in c.execute("select payload from records where kind='sample' order by seq")
            ]
            assert c.execute("pragma integrity_check").fetchone()[0] == "ok"
            captures.append(
                [
                    folder,
                    db.name,
                    digest(db),
                    len(records),
                    c.execute("select count(*) from spans").fetchone()[0],
                    c.execute("select count(*) from incidents").fetchone()[0],
                ]
            )
            if folder not in ["vision-run", "stability-render"]:
                continue
            events = list(
                c.execute(
                    "select type,id,at_ms from events where type in ('vision_result_timeout','link_lost','link_restored','sequence_gap') order by id"
                )
            )
            if folder == "vision-run":
                trigger = next(x for x in records if x["id"] == events[0]["id"])
                ros = trigger["data"]["ros"]
                rate = ros["rates"]["/robot_vision/results"]
                assert rate["age_s"] > ros["timeout_s"] and rate["timeout"]
                facts.update(
                    timeout_s=ros["timeout_s"],
                    observed_age_s=rate["age_s"],
                    timeout_trigger=events[0]["id"],
                )
                frames = defaultdict(dict)
                for r in c.execute("select payload from spans where pipeline='vision'"):
                    s = json.loads(r[0])
                    frames[s["sequence"]][s["stage"]] = s
                seq = sorted(frames)
                assert seq == list(range(1, 226))
                output = []
                peak = 0
                for i, n in enumerate(seq):
                    f = frames[n]
                    a = f["local_e2e"]["attributes"]
                    if i:
                        lo = max(0, i - 29)
                        dt = f["tracking"]["end_ns"] - frames[seq[lo]]["tracking"]["end_ns"]
                        approx = (i - lo) * 1e9 / dt
                        error = abs(approx - a["fps"])
                        output.append(
                            [
                                n,
                                seq[lo],
                                a["fps"],
                                approx,
                                error,
                                a["queue_length"],
                                f["queue_wait"]["duration_ns"] / 1e6,
                            ]
                        )
                        peak = max(peak, error)
                facts.update(
                    fps_median_abs_diff=statistics.median(x[4] for x in output),
                    fps_max_diff=peak,
                    nonzero_queue=sum(x[5] > 0 for x in output),
                )
                seen = {
                    x["source"]: x["zone"]
                    for rec in records
                    for x in rec["data"]["hardware"]["temperatures"]
                }
                for raw, zone in sorted(seen.items()):
                    current = Path("/sys/class/thermal", raw, "type").read_text().strip()
                    delta = [abs(float(r[-1])) for r in rows("board-check") if r[1] == zone]
                    assert delta and current == zone
                    sensors.append(
                        [raw, zone, current, len(delta), statistics.median(delta), max(delta)]
                    )
            else:
                assert [x["type"] for x in events] == [
                    "link_lost",
                    "link_restored",
                    "sequence_gap",
                ]
                missing = [
                    n
                    for n in range(1, records[-1]["seq"] + 1)
                    if n not in {x["seq"] for x in records}
                ]
                recovery = next(
                    x["data"]["agent"]["recovery_ms"]
                    for x in records
                    if x["data"]["agent"]["recovery_ms"] is not None
                )
                facts.update(
                    receiver_gap_ms=events[1]["at_ms"] - events[0]["at_ms"],
                    agent_recovery_ms=recovery,
                    missing=missing,
                )
            with service(db) as (url, _):
                session = records[0]["session"]
                inc = api(url, "incidents", session=session, context=1)
                for item in inc:
                    ident = item["incident_id"]
                    row = c.execute(
                        "select * from incidents where incident_id=?", (ident,)
                    ).fetchone()
                    data = c.execute(
                        "select r.id,r.payload from records r join incident_records m on r.id=m.id and r.session=m.session where m.incident_id=?",
                        (ident,),
                    )
                    clock = {r[0]: json.loads(r[1])["receiver_mono_ms"] for r in data}
                    before = clock[row["first_id"]] - clock[min(clock)]
                    after = clock[max(clock)] - clock[row["last_trigger_id"]]
                    assert item["coverage"] == {
                        "records": len(clock),
                        "pre_ms": before,
                        "post_ms": after,
                    }
                    assert row["state"] == item["state"]
                    windows.append(
                        [
                            folder,
                            len(clock),
                            before,
                            after,
                            item["state"],
                            ",".join(x["type"] for x in events),
                        ]
                    )
    table("local-sources", "本地试验 文件 哈希 样本 阶段 故障窗口", captures)
    table("incident-check", "试验 窗口记录数 前ms 后ms 状态 观测事件", windows)
    table("sensors", "来源 Agent名称 sysfs类型 近邻数 绝对差中位摄氏度 最大绝对差摄氏度", sensors)
    table("fps", "结果序号 起始帧 业务FPS 跟踪完成点重算FPS 绝对差 槽占用 排队ms", output)
    save("field.json", facts)
    print(len(windows), len(sensors), len(output), facts)
    assert len(windows) == 2 and len(sensors) == 6 and len(output) == 224


if __name__ == "__main__":
    main()
