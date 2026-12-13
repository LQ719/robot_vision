"""Enumerate source surfaces, schema, protocol and leaf-field paths before verification."""

import re
import subprocess
import sys

from base import DBS, OUT, ROOT, digest, read, rows, save, table

sys.path.insert(0, str(ROOT / "server"))
import metrics

sources = []
routes = []
sql = {}
lineage = []
for name in subprocess.check_output(
    ["git", "ls-files"], cwd=ROOT, text=True
).splitlines():
    p = ROOT / name
    if (
        name.startswith(("audit/", "docs/audit/"))
        or name == "docs/DATA_ACCURACY_AUDIT.md"
        or p.suffix in (".png", ".jpg")
    ):
        continue
    s = p.read_text()
    sources.append([name, len(s.splitlines()), digest(p)])
    for i, l in enumerate(s.splitlines(), 1):
        if (
            name == "server/app.py"
            and "/api/" in l
            or name == "server/query.py"
            and "endpoint " in l
        ):
            routes.append([name, i, l.strip()])
        if (
            name.startswith(
                ("scripts/", "capture/", "server/", "adapters/", "src/", "include/")
            )
            and p.suffix in (".py", ".cpp", ".hpp", "")
            and re.search(
                r"([a-z_]*(?:_ms|_ns|_pct|_hz|_bytes|_count|_rate|_fps)\b|quantile|percentile|\bmedian\b|stddev)",
                l,
                re.I,
            )
        ):
            lineage.append([name, i, l.strip()[:230]])
for p in DBS:
    with read(p) as c:
        sql[p.name] = {
            r[0]: r[1]
            for r in c.execute("SELECT name,sql FROM sqlite_master WHERE type='table'")
        }
save("schema.json", sql)
table("sources", "文件 行数 SHA256", sources)
table("drivers", "代码 行 采集及统计字段", lineage)
table("routes", "代码 行 API分支", routes)
table(
    "registry",
    "ID 名称 采集端 量纲 公式 采样 时间基准",
    [
        [
            k,
            d["name_zh"],
            d["source"],
            d["unit"],
            d["formula"],
            d["sampling"],
            d["clock_domain"],
        ]
        for k, d in metrics.REGISTRY.items()
    ],
)
branches = {
    "overview": "system hardware network agent",
    "process": "process task",
    "network": "network agent",
    "robot": "ros hardware",
    "latency": "spans resources",
    "events": "events",
    "incidents": "incidents artifacts",
    "history": "sessions summary distribution",
    "collection": "collection",
    "experiments": "experiments lab",
    "missions": "missions detections",
    "workbench": "metadata settings system",
    "app": "SSE latest",
    "business": "ros graph",
    "evidence": "incident",
    "correlation": "profile",
    "distribution": "distribution",
    "timeline": "timeline",
    "waterfall": "traces",
    "spatial": "mission",
    "profileCharts": "profile",
    "charts": "window",
    "metrics": "metrics",
}
table(
    "initial",
    "视图 行 位置 标识 数据族 状态",
    [
        [f, l, k, n, branches.get(f.split("/")[-1].split(".")[0], "shared"), "BLOCKED"]
        for f, l, c, k, n, e in rows("sites")
        if k in ("cards", "table", "tuple")
        or k == "call"
        and n in ("line", "trend", "metricHelp", "point", "status", "sensor")
    ],
)
before = OUT / "database-sha256.json"
if before.exists():
    assert __import__("json").loads(before.read_text()) == {
        p.name: digest(p) for p in DBS
    }
else:
    save(before.name, {p.name: digest(p) for p in DBS})
print(
    len(sources), len(lineage), len(routes), len(metrics.REGISTRY), len(rows("initial"))
)
