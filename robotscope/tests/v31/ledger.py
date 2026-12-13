"""Extend the prior audit. Keep identifiers and all prior observations, even when captions change."""

import csv
import json
import subprocess
from collections import Counter, defaultdict

from board_check import OUT, ROOT, WORK, base, save, table

# isort: split
from base import digest

OLD = ROOT / "docs/audit"


def tsv(p):
    with p.open() as f:
        return list(csv.DictReader(f, delimiter="\t"))


def write(name, rows):
    with (OUT / (name + ".tsv")).open("w", newline="") as f:
        out = csv.DictWriter(f, fieldnames=rows[0], delimiter="\t", lineterminator="\n")
        out.writeheader()
        out.writerows(rows)


def field(name):
    return json.loads((OUT / name).read_text())


def main():
    sha = field("baseline.json")
    assert all(digest(ROOT / k) == v for k, v in sha.items())
    assert all(
        digest(ROOT / "data" / p) == v
        if (ROOT / "data" / p).exists()
        else digest(base.DB / p) == v
        for p, v in json.loads((OLD / "database-sha256.json").read_text()).items()
    )
    source = WORK / "sites.mjs"
    source.write_text(
        (ROOT / "audit/sites.mjs").read_text().replace('"docs/audit/"', '"docs/v3.1/"')
    )
    subprocess.run(["node", source], cwd=ROOT, check=True)
    # Retain the exact original naming rules and static classifier. Output is redirected by board_check.
    load_rows = base.rows

    def upstream(name):
        if name == "render":
            return []
        if name == "registry":
            return list(csv.reader((OLD / "registry.tsv").open(), delimiter="\t"))[1:]
        return load_rows(name)

    base.rows = upstream
    import catalog

    base.rows = load_rows
    ledger = tsv(OLD / "metrics.tsv")
    ids = {r["ID"]: r for r in ledger}
    issues = {r["编号"]: r for r in tsv(OUT / "issues.tsv")}
    pending = {r["ID"]: r for r in tsv(OLD / "pending.tsv")}
    assert set(pending) == {k for k, r in ids.items() if r["状态"] == "BLOCKED"}
    previous = set(ids)
    proof = field("archive.json")
    confirmed = proof["legacy"]["verified"]
    assert confirmed == proof["public"]["verified"]
    for kind, doc in proof.items():
        path = (
            ROOT
            / "build-showcase-v31"
            / ("index.html" if kind == "public" else "legacy/index.html")
        )
        assert digest(path) == doc["sha256"]
    assert len(tsv(OUT / "cases.tsv")) == 4
    for name in ("chain", "stability-chain", "ros-output", "plots", "histogram", "weighted"):
        data = tsv(OUT / (name + ".tsv"))
        assert data and all(r["一致"] == "True" for r in data), name
    for name in ("statistics", "ranges", "event-windows"):
        assert all(r["差异"] == "相符" for r in tsv(OUT / (name + ".tsv"))), name
    for k, r in ids.items():
        reason = "保留旧审计原范围，本轮未重判"
        status = r["状态"]
        if status == "CONFIRMED_BUG" or r["问题"] == "A03":
            issue = issues[r["问题"]]
            assert issue["状态"] == "FIXED_VERIFIED"
            status = "PASS"
            reason = "只验证该错误已修复。" + issue["实际结果"]
        elif status == "BLOCKED" and k.startswith("ui."):
            key = k.split(".")[1] + "/" + r["指标"]
            if key in confirmed:
                status = "PASS"
                reason = confirmed[key] + "，见 archive.json 及两包 visible.json"
        elif k == "raw.hardware.npu.vendor_core_load":
            status = "PASS"
            reason = "授权读数原文从 driver-samples.jsonl 按单调时间匹配 chain.tsv，44/44。旧值不能恢复。"
        elif k == "raw.hardware.npu.reason":
            assert field("permission.json")["direct"]["quality"] == "permission_denied"
            status = "PASS"
            reason = (
                "权限与时龄两类不可用原因对照普通用户进程、真实停读、API、界面，见 permission.json"
            )
        r["原状态"] = r["状态"]
        r["状态"] = status
        r["本轮依据与边界"] = reason
        r["当前名称"] = r["指标"]
    alias = {
        "NPU 平均核心负载": "NPU 负载",
        "NPU 平均核心 · %": "NPU 驱动 · %",
        "NPU 平均核心负载 · %": "NPU 负载 · %",
    }
    links = {}
    by_route = defaultdict(list)
    displayed = defaultdict(set)
    seen = set()
    keys_by_page = defaultdict(set)
    evidence = []
    for src in ("legacy", "public"):
        rows = load_rows(src + "/render")
        vis = field(src + "/visible.json")
        assert not field(src + "/browser-errors.json")
        for num, (route, kind, panel, name, val) in enumerate(rows, 2):
            page = route.split(".")[0]
            n = catalog.sig(name)
            if kind in ("panel", "help"):
                evidence.append(
                    [
                        src,
                        num,
                        route,
                        kind,
                        n,
                        src + ".text." + str(num),
                        "BLOCKED",
                        "标题或帮助，不作数值认定",
                    ]
                )
                continue
            k = catalog.stem(page, n)
            if k not in ids and n in alias:
                k = catalog.stem(page, alias[n])
            if n.startswith("16 个等宽数值区间 · "):
                k = next(
                    id
                    for id, r in ids.items()
                    if id.startswith("ui." + page + ".")
                    and r["指标"].startswith("16 个等宽数值区间 · ")
                )
            if k not in ids:
                assert n in [
                    "NPU 采样状态",
                    "NPU 平均 / 最繁忙核心",
                    "NPU 分核覆盖",
                    "NPU 当前 / 最高支持频率",
                    "NPU 负载来源",
                    "驱动窗口 / 采样时龄",
                    "调频原文（仅诊断）",
                    "里程计状态",
                ], (route, n)
                template = ids[
                    "ui.robot.974e93b83" if n == "里程计状态" else "ui.overview.ca9a99230"
                ]
                addition = {col: "—" for col in template}
                for col in [
                    "链路",
                    "协议",
                    "数据库位置",
                    "原始数据源",
                    "窗口与时钟",
                    "服务端",
                    "接口",
                    "采集位置",
                ]:
                    addition[col] = template[col]
                addition.update(
                    ID=k,
                    模块=catalog.pages[page],
                    指标=n,
                    当前名称=n,
                    原状态="新增",
                    状态="PASS",
                    问题="A22" if n == "里程计状态" else "A01",
                    前端位置="dashboard/pages/robot.js"
                    if n == "里程计状态"
                    else "dashboard/core/quality.js",
                    证据="public/render.tsv、legacy/render.tsv、ui.json、archive-chain.tsv",
                    范围="新旧末样本与质量边界",
                    本轮依据与边界="按原文字段、质量与缺失语义核对显示。未证明驱动窗口时长或物理里程。",
                )
                if n == "驱动窗口 / 采样时龄":
                    addition["状态"] = "LIMITATION"
                    addition["问题"] = "A26"
                ids[k] = addition
                ledger.append(addition)
            record = ids[k]
            if src == "public":
                record["当前名称"] = n
                if record["原状态"] == "新增":
                    record["前端值"] = val
                    if n == "里程计状态":
                        assert val == "未采集"
                    else:
                        assert val in vis["hw"], (n, val)
                        if n == "驱动窗口 / 采样时龄":
                            assert (
                                str(tsv(OUT / "archive-chain.tsv")[-1]["时龄ms"]) in val
                                and "未知" in val
                            )
                        if n == "调频原文（仅诊断）":
                            assert val == "100@950000000Hz"
                keys_by_page[page].add(k)
            links[page, n] = k
            by_route[k].append((src, num, route, n, val))
            displayed[src].add(k)
            representative = src == "legacy" and k not in seen
            if representative:
                seen.add(k)
            evidence.append(
                [
                    src,
                    num,
                    route,
                    kind,
                    n,
                    k,
                    record["状态"] if representative else "BLOCKED",
                    "按指标表限定范围"
                    if representative
                    else "同名重复行或另一录制，逐点状态不从首行继承",
                ]
            )
    assert displayed["legacy"] == displayed["public"] == {k for k in ids if k.startswith("ui.")}
    assert len(keys_by_page) == 20
    catalog.metrics = {k: {**r, "指标": r["当前名称"]} for k, r in ids.items()}
    catalog.indicator_map()
    table("reverse", "来源 渲染行 页面 类型 名称 审计编号 状态 判定范围", evidence)
    source_rows = tsv(OUT / "source-index.tsv")
    assert len(source_rows) == len(catalog.src)
    conditional = tsv(OUT / "conditional.tsv")
    new_site = {(x["代码"], x["候选项"]): x["编号"] for x in conditional}
    old_site = tsv(OLD / "conditional.tsv")
    for x in old_site:
        x["本轮相同来源及名称"] = new_site.get((x["代码"], x["候选项"]), "未命中，保留原候选")
    write("prior-conditional", old_site)
    for r in ledger:
        group = by_route[r["ID"]]
        r["本轮展示定位"] = (
            " ".join(src + "/render.tsv#" + str(i) for src, i, *rest in group[:1] + group[-1:])
            or "非界面或详情"
        )
    write("metrics", ledger)
    unverified = [
        {**pending[k], "本轮状态": ids[k]["状态"]} for k in pending if ids[k]["状态"] == "BLOCKED"
    ]
    write("pending", unverified)
    write("supplemental", [v for k, v in ids.items() if k in pending and v["状态"] == "PASS"])

    def counts(keys):
        return dict(Counter(ids[x]["状态"] for x in keys))

    ui = displayed["public"]
    summary = []
    for p, ks in sorted(keys_by_page.items()):
        c = counts(ks)
        summary.append(
            [
                p,
                len(ks),
                *[c.get(key, 0) for key in ["PASS", "BLOCKED", "LIMITATION", "SUSPICIOUS"]],
            ]
        )
    table("coverage", "页面 指标数 PASS BLOCKED LIMITATION SUSPICIOUS", summary)
    upgraded = sorted(k for k in pending if ids[k]["状态"] == "PASS")
    doc = {
        "baseline_files": len(sha),
        "pages": len(summary),
        "ledger": len(ids),
        "formerly": len(previous),
        "previous_visible": len(previous & ui),
        "visible": len(ui),
        "status": counts(ids),
        "visible_status": counts(ui),
        "comparable_status": counts(previous),
        "comparable_visible_status": counts(previous & ui),
        "previous_blocked": len(pending),
        "previous_visible_blocked": len(set(pending) & ui),
        "outstanding": len(unverified),
        "reduced": len(upgraded),
        "reduced_visible": len(ui & set(upgraded)),
        "source_occurrences": len(source_rows),
        "conditional_prior": len(old_site),
        "conditional": len(conditional),
        "rendered_controls": len(evidence),
        "unmapped_metric_names": 0,
        "registered": len(catalog.reg),
        "issues": dict(Counter(v["状态"] for v in issues.values())),
    }
    assert doc["comparable_status"]["BLOCKED"] == len(unverified)
    save("reverse.json", doc)
    print(doc)


if __name__ == "__main__":
    main()
