"""Fast verification of saved V3.1 evidence. No hardware activity or network access."""

import csv
import hashlib
import json
import re
import subprocess
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
E = ROOT / "docs/v3.1"


def sha(p):
    with p.open("rb") as f:
        h = hashlib.sha256()
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
        return h.hexdigest()


def rows(p):
    with p.open() as f:
        return list(csv.DictReader(f, delimiter="\t"))


def saved(name):
    return json.loads((E / name).read_text())


def main():
    old = saved("baseline.json")
    assert all(sha(ROOT / p) == digest for p, digest in old.items())
    db = saved("../audit/database-sha256.json")
    for k, digest in db.items():
        p = ROOT / "data" / k
        if not p.is_file():
            p = ROOT / "data/v3-acceptance-20261213" / k
        assert sha(p) == digest, k
    print("PASS previous material", len(old), "DB digests", len(db))
    issues = {r["编号"]: r for r in rows(E / "issues.tsv")}
    prior = rows(E.parent / "audit/issues.tsv")
    fixed = [r["编号"] for r in prior if r["状态"] == "CONFIRMED_BUG"]
    assert len(fixed) == 16
    for k in fixed + ["A25", "A26"]:
        assert issues[k]["状态"] == "FIXED_VERIFIED" and issues[k]["实际结果"] != "待验证"
    print(
        "PASS original issues",
        len(fixed),
        "extra A25,A26",
        Counter(r["状态"] for r in issues.values()),
    )
    reverse = saved("reverse.json")
    ledger = rows(E / "metrics.tsv")
    metrics = {r["ID"]: r for r in ledger}
    unseen = rows(E / "pending.tsv")
    assert len(metrics) == len(ledger) == reverse["ledger"]
    assert {i for i, v in metrics.items() if v["状态"] == "BLOCKED"} == {r["ID"] for r in unseen}
    rev = rows(E / "reverse.tsv")
    assert len(rev) == reverse["rendered_controls"]
    names = {r["审计编号"] for r in rev if r["类型"] not in ("help", "panel")}
    assert names == {k for k in metrics if k.startswith("ui.")}
    assert not any(r["状态"] == "CONFIRMED_BUG" for r in ledger)
    print("PASS visible", len(names), "entries", len(ledger), "blocked", len(unseen))
    cases = saved("archive.json")
    for name, doc in cases.items():
        html = (
            ROOT
            / "build-showcase-v31"
            / ("legacy/index.html" if name == "legacy" else "index.html")
        )
        assert sha(html) == doc["sha256"]
        assert not saved(name + "/browser-errors.json")
        assert len(rows(E / name / "views.tsv")) == 58
        assert sum(1 for r in rev if r["来源"] == name) == len(rows(E / name / "render.tsv"))
        print("PASS offline HTML", name, doc["sha256"])
    local = ROOT / "data/v3.1-private"
    for r in rows(E / "local-sources.tsv"):
        fn = {"vision-run": "board", "stability-render": "stability", "short/on": "vision"}.get(
            r["本地试验"]
        )
        if fn:
            assert sha(local / (fn + ".sqlite")) == r["哈希"]
    subprocess.run(
        ["git", "check-ignore", "-q", str(local / "vision.sqlite")], cwd=ROOT, check=True
    )
    for name in ("chain", "ros-output", "stability-chain", "weighted", "plots", "histogram"):
        result = rows(E / (name + ".tsv"))
        assert result and all(r["一致"] == "True" for r in result)
    for name in ("ranges", "statistics", "event-windows"):
        result = rows(E / (name + ".tsv"))
        assert result and all(r["差异"] == "相符" for r in result)
    print("PASS capture hashes, ignored raw DB, wire chains, stats, plots and zoom")
    assert (
        saved("permission.json")["expired"]["age_ms"]
        > saved("permission.json")["expired"]["ttl_ms"]
    )
    tests = [
        line.split("\t") for line in (E / "tests.txt").read_text().splitlines() if "\t" in line
    ]
    assert len(tests) == 19 and all(code == "0" for name, code in tests), tests
    for report in (
        E.parent / "DATA_ACCURACY_REMEDIATION.md",
        E / "runbook.md",
        E / "metrics_dictionary.md",
    ):
        for link in re.findall(r"\]\(([^)]+)\)", report.read_text()):
            assert (report.parent / link).exists(), link
    print("PASS regression outcomes and local documentation links")


if __name__ == "__main__":
    main()
