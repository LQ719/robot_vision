"""Verify the raw CSV export, scope behavior and all historical incident intervals without publishing payloads."""

import csv
import io
import subprocess
import sys

from base import DBS, ROOT, json, read, save, table
from service import api, key, service


def main():
    summary = {}
    incidents = []
    for path in DBS:
        with read(path) as c, service(path) as (url, copy):
            r = json.loads(
                c.execute(
                    "select payload from records where kind='sample' order by id desc limit 1"
                ).fetchone()[0]
            )
            q = key(r)
            listed = api(url, "incidents", **q, context=1)
            for i, g in enumerate(listed, 1):
                record = c.execute(
                    "select * from incidents where incident_id=?", (g["incident_id"],)
                ).fetchone()
                links = c.execute(
                    "select r.id,r.payload,r.received_ms from records r join incident_records m on m.id=r.id and m.session=r.session where m.incident_id=? order by r.id",
                    (g["incident_id"],),
                ).fetchall()
                ms = {a: json.loads(v)["receiver_mono_ms"] for a, v, t in links}
                trigger = record["first_id"]
                last = record["last_trigger_id"]
                pre = ms[trigger] - ms[min(ms)]
                post = ms[max(ms)] - ms[last]
                expected = dict(records=len(ms), pre_ms=pre, post_ms=post)
                incidents.append(
                    [
                        path.stem,
                        i,
                        record["state"],
                        len(ms),
                        pre,
                        post,
                        g["coverage"]["pre_ms"],
                        g["coverage"]["post_ms"],
                        g["coverage"] == expected,
                        0 <= pre and 0 <= post and ms[trigger] <= ms[last],
                    ]
                )
            if path.stem in ("motion", "vision", "vision-long"):
                csv.field_size_limit(8 * 1024 * 1024)
                payload = subprocess.check_output(
                    [
                        sys.executable,
                        ROOT / "scripts/export.py",
                        "--db",
                        copy,
                        "--format",
                        "csv",
                    ],
                    text=True,
                )
                rows = list(csv.DictReader(io.StringIO(payload)))
                raw = [
                    json.loads(x[0])
                    for x in c.execute("select payload from records order by id")
                ]
                for row, src in zip(rows, raw, strict=True):
                    assert json.loads(row["payload_json"]) == src
                    for field in row.keys() - {"payload_json"}:
                        x = src.get(
                            field,
                            src.get("data", {}).get(
                                field, src.get("data", {}).get("system", {}).get(field)
                            ),
                        )
                        assert row[field] == ("" if x is None else str(x))
                summary[path.stem] = {"csv_payload_and_columns": len(rows)}
                if path.stem == "vision":
                    t = c.execute(
                        "select min(received_ms) from records where kind='sample'"
                    ).fetchone()[0]
                    zero = api(
                        url,
                        "distribution",
                        **q,
                        **{"from": t + 1, "to": t + 2, "metric": "cpu"},
                    )
                    summary["local_weight_ms"] = zero["weight_ms"]
                    summary["latest_outside"] = len(
                        api(url, "latest", **q, **{"from": r["received_ms"] + 1000000})
                    )
    table(
        "incidents",
        "库 编号 状态 记录数 前窗ms 后窗ms API前窗ms API后窗ms 一致 非负有序",
        incidents,
    )
    save("closures.json", summary)


if __name__ == "__main__":
    main()
