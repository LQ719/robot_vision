"""Attach complete, row-level decisions without replacing the human audit narrative."""

import csv
from collections import defaultdict

from base import OUT, ROOT, load, rows

MARK = "<!-- 由 audit/appendix.py 自此重建 -->"


def render(x):
    return (
        str(x)
        .replace("|", "／")
        .replace("<", "&lt;")
        .replace(">", "&gt;")
        .replace("`", "ˋ")
        .replace("\n", " ")
        .replace("；", "，")
    )


def row(values):
    return "|" + "|".join(render(x) for x in values) + "|"


def main():
    path = ROOT / "docs/DATA_ACCURACY_AUDIT.md"
    prose, found, _ = path.read_text().partition(MARK)
    assert found
    meta = load("reverse.json")
    out = [prose.rstrip(), "", MARK, "", "## 附表一　逐问题复现、证据和回归", ""]
    for r in sorted(
        rows("issues"), key=lambda v: (v[1], v[2] != "CONFIRMED_BUG", v[0])
    ):
        (
            key,
            level,
            status,
            module,
            name,
            shown,
            source,
            expect,
            location,
            logic,
            steps,
            impact,
            fix,
            retest,
            proof,
        ) = r
        out.extend(
            [
                f"### {key}　{level}　{module} · {name}　{status}",
                "",
                "|检查项|记录|",
                "|---|---|",
            ]
        )
        for title, details in [
            ("当前显示", shown),
            ("原始输入", source),
            ("独立结论", expect),
            ("源码", location),
            ("具体逻辑", logic),
            ("复现", steps),
            ("影响范围", impact),
            ("最小修复建议", fix),
            ("修复后验证", retest),
        ]:
            out.append(row([title, details]))
        out.append(
            row(
                [
                    "证据",
                    " · ".join(
                        "[" + n + "](audit/" + n + ")" if "/" not in n else n
                        for n in proof.split()
                    ),
                ]
            )
        )
        out.append("")
    out.extend(
        [
            "## 附表二　各页面展示项覆盖",
            "",
            "|路由|出现数|展示项|PASS|确认错误|可疑|限制|未核|不适用|直接关联问题|",
            "|---|---:|---:|---:|---:|---:|---:|---:|---:|---|",
        ]
    )
    out.extend(row(x) for x in rows("coverage"))
    out.extend(
        [
            "",
            "## 附表三　逐项指标审计",
            "",
            "前端位置是表达式、控件声明或动态模块入口。证据对应的选区、精度、计算式和字段链路请按 ID 查询 [完整表](audit/metrics.tsv)。动态重复行、标题和帮助的单独状态见 [反向索引](audit/reverse.tsv)。尚未触发的 [条件候选](audit/conditional.tsv) 单列。没有可比原始输入的值不作物理真值证明。",
            "",
            "表中 UI 指实际控件，raw 为末样本公开详情，其他 ID 见注册和专项。对同一渲染项，列出首个具备内容的样例。问题复现可来自不同时间或夹具，需按问题编号核对具体条件。",
            "",
        ]
    )
    with (OUT / "metrics.tsv").open() as f:
        ledger = list(csv.DictReader(f, delimiter="\t"))
    groups = defaultdict(list)
    for m in ledger:
        id = m["ID"]
        ident = (
            "公开展示 · " + m["模块"]
            if id.startswith("ui.")
            else (
                "包中原始详情 · " + m["链路"]
                if id.startswith("raw.")
                else "注册与专项 · " + m["模块"]
            )
        )
        groups[ident].append(m)
    for key, items in sorted(groups.items()):
        out.extend(
            [
                "### " + key,
                "",
                "|ID|模块|名称|来源|原始值|库值|API 值|前端值|独立验证值或边界|状态|级别 / 问题|源码位置|",
                "|---|---|---|---|---|---|---|---|---|---|---|---|",
            ]
        )
        for m in items:
            out.append(
                row(
                    [
                        m[k]
                        for k in (
                            "ID",
                            "模块",
                            "指标",
                            "原始数据源",
                            "原始值",
                            "库值",
                            "API值",
                            "前端值",
                            "独立值",
                            "状态",
                        )
                    ]
                    + [
                        m["级别"] + " / " + m["问题"] if m["问题"] != "—" else "—",
                        m["前端位置"],
                    ]
                )
            )
        out.append("")
    assert len(ledger) == meta["ledger"]
    path.write_text("\n".join(out))


if __name__ == "__main__":
    main()
