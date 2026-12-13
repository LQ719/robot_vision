"""Validate the report, historical review, evidence links and open action list."""

import re
from collections import Counter

from base import OUT, ROOT, load, rows


def main():
    report = ROOT / "docs/DATA_ACCURACY_AUDIT.md"
    text = report.read_text()
    audit = load("reverse.json")
    issues = rows("issues")
    assert {x[0] for x in issues} == set(re.findall(r"^### (A\d+)　", text, re.M))
    history = [s for s in text.splitlines() if s.startswith("|H") and s[2:4].isdigit()]
    assert [line[1:4] for line in history] == [f"H{i:02d}" for i in range(1, 14)]
    assert all(len(line.split("|")) == 6 and "](audit/" in line for line in history)
    assert len(rows("coverage")) == audit["pages"] == 20
    assert set(x[0] for x in rows("pending")) == {
        x[0] for x in rows("metrics") if x[14] == "BLOCKED"
    }
    for x in rows("metrics"):
        assert "\n|" + x[0] + "|" in text, x[0]
    for kind in ["status", "visible_status"]:
        stats = audit[kind]
        counts = [
            stats.get(k, 0)
            for k in (
                "PASS",
                "CONFIRMED_BUG",
                "SUSPICIOUS",
                "LIMITATION",
                "BLOCKED",
                "NOT_APPLICABLE",
            )
        ]
        assert "|" + str(sum(counts)) + "|" + "|".join(map(str, counts)) + "|" in text
        assert (
            f"{counts[0] + counts[1]} "
            + ("行" if kind == "status" else "个展示项")
            + "有明确对错裁定"
            in text
        )
    assert Counter(x[2] for x in issues) == audit["issue_status"]
    assert sum(audit["bugs"].values()) == audit["issue_status"]["CONFIRMED_BUG"]
    assert audit["coverage_errors"] == 0
    assert audit["outstanding"] == audit["status"]["BLOCKED"]
    assert (
        f"{audit['curves']} 条实际 SVG 曲线" in text
        and f"{audit['curve_points']} 个点" in text
    )
    assert str(max(float(row[5]) for row in rows("plots"))) + " px" in text
    files = [report, OUT / "TASKS.md", ROOT / "audit/README.md"]
    refs = 0
    for path in files:
        for link in re.findall(r"\]\(([^)]+)\)", path.read_text()):
            if not link.startswith(("#", "http://", "https://")):
                assert (path.parent / link.partition("#")[0]).is_file(), (path, link)
                refs += 1
    for folder in [ROOT / "audit", OUT]:
        for p in folder.rglob("*"):
            assert p.suffix not in [
                ".sqlite",
                ".db",
                ".sqlite3",
                ".zip",
                ".bag",
                ".mcap",
                ".db3",
                ".html",
            ], p
            if p.is_file():
                with p.open("rb") as f:
                    assert not f.read(16).startswith(b"SQLite format 3")
    assert all(len(r) == 15 and all(r) for r in issues)
    print(
        f"核对 {audit['pages']} 页、{audit['ledger']} 行、{len(history)} 条历史线索、{len(issues)} 张问题卡和 {refs} 个本地引用，未发现缺项。"
    )
    print("该检查验证报告与证据索引一致，数据结论以逐项状态为准。")


if __name__ == "__main__":
    main()
