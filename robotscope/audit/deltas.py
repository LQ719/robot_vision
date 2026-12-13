"""Compare waterfall occurrence pairing and diagnosis on control traces with repeated locks."""

from collections import defaultdict

from base import DB, json, pct, read, table


def main():
    task = defaultdict(list)
    children = defaultdict(list)
    with read(DB / "motion.sqlite") as c:
        for r in c.execute(
            "select payload from spans where pipeline='control' order by received_ms desc,rowid desc"
        ):
            s = json.loads(r[0])
            if s["stage"] == "execution":
                task[s["process_instance_id"]].append(s)
            elif s["stage"] == "lock_wait":
                children[s["trace_id"]].append((s["start_ns"], s["duration_ns"]))
    rows = []
    for group in task.values():
        ranked = sorted(group, key=lambda s: (s["duration_ns"], s["received_ms"]))
        ref = ranked[(len(ranked) - 1) // 2]
        base = [v for _, v in sorted(children[ref["trace_id"]])]
        if not base:
            continue
        for s in reversed(ranked):
            if s == ref:
                continue
            curr = [v for _, v in sorted(children[s["trace_id"]])]
            if len(curr) < 2:
                continue
            picked = max(range(len(curr)), key=lambda i: curr[i])
            if picked == 0:
                continue
            ref_same = base[picked] if len(base) > picked else None
            if ref_same == base[0]:
                continue
            rows.append(
                [
                    len(group),
                    ref["sequence"],
                    s["sequence"],
                    s["duration_ns"],
                    base[0],
                    ref_same,
                    curr[0],
                    curr[picked],
                    curr[picked] - base[0],
                    curr[picked] - ref_same if ref_same is not None else None,
                    s["duration_ns"] >= pct([x["duration_ns"] for x in group], 95),
                ]
            )
    table(
        "same-stage",
        "该进程周期 参考序号 所选序号 周期执行ns 参考锁1ns 参考同次ns 本次锁1ns 本次最慢锁ns 诊断变化ns 表格变化ns P95尾部",
        rows,
    )


if __name__ == "__main__":
    main()
