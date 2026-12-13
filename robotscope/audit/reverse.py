"""Reverse the rendered control inventory and JS locations into the decision ledger."""

import collections
import csv
import subprocess

from base import DBS, OUT, ROOT, digest, load, rows, save, table
from pending import write_pending


def main():
    pages = "overview hardware process network robot latency exploration map plans vision patrol experiments training performance history collection reports incidents events settings".split()
    known = [
        "PASS",
        "CONFIRMED_BUG",
        "SUSPICIOUS",
        "LIMITATION",
        "BLOCKED",
        "NOT_APPLICABLE",
    ]
    with (OUT / "metrics.tsv").open() as f:
        ledger = list(csv.DictReader(f, delimiter="\t"))
    metrics = {r["ID"]: r for r in ledger}
    assert len(metrics) == len(ledger)
    codes = {r[0] for r in rows("issues")}
    for r in ledger:
        assert r["状态"] in known
        assert r["问题"] in codes | {"—"}
        if r["状态"] == "CONFIRMED_BUG":
            assert r["问题"] in codes
        if r["状态"] == "PASS":
            assert r["独立值"] != "缺少独立参照" and r["证据"]
    assert all(k[0] in metrics for k in rows("registry"))
    sites = [
        line.split("\t") for line in (OUT / "sites.tsv").read_text().splitlines()[1:]
    ]
    source_index = rows("source-index")
    assert len(sites) == len(source_index)
    candidates = {r[0] for r in rows("conditional")}
    for i, (js, check) in enumerate(zip(sites, source_index), 2):
        assert check[:5] == [str(i), *js[:4]]
        assert (
            check[6] in candidates
            or check[6] in metrics
            or check[6] == "site." + str(i)
        )
        assert check[7] in known
    control = rows("render")
    rev = rows("reverse")
    assert len(control) == len(rev)
    counts = collections.Counter()
    nominal = collections.defaultdict(set)
    for i, ((route, k, p, n, v), c) in enumerate(zip(control, rev), 2):
        assert [str(i), route, k] == c[:3] and c[5] in known
        name = route.split(".")[0]
        assert name in pages
        if k not in ("panel", "help"):
            assert c[4] in metrics and metrics[c[4]]["指标"] == c[3]
            nominal[name].add(c[4])
            counts[name] += 1
        else:
            assert c[4] in metrics or c[4] == "text." + str(i)
    assert set(nominal) == set(pages)
    summary = []
    for page in pages:
        ids = nominal[page]
        assert ids == {k for k in metrics if k.startswith("ui." + page + ".")}
        counter = collections.Counter(metrics[key]["状态"] for key in ids)
        issues = sorted({metrics[key]["问题"] for key in ids} - {"—"})
        summary.append(
            [
                page,
                counts[page],
                len(ids),
                *[counter[k] for k in known],
                ",".join(issues) or "—",
            ]
        )
    table("coverage", "页面 出现数 展示项 " + " ".join(known) + " 问题", summary)
    for x in rows("statistics"):
        assert x[-1] == "相符"
    for x in rows("ranges"):
        assert x[-1] == "相符"
    for x in rows("weighted"):
        assert x[-1] == "True"
    for x in rows("cards"):
        assert x[-1] == "True"
    for x in rows("display"):
        assert x[-1] == "True", x
    for x in rows("derived"):
        assert x[2] == x[3]
    for name in ["plots", "histogram", "bindings"]:
        for x in rows(name):
            assert x[-1] == "True"
    for x in rows("bindings"):
        src = control[int(x[2]) - 2]
        assert (x[0], x[1], x[8]) == (src[0].partition(".")[0], src[3], src[4]) and x[
            8
        ] == x[9]
    for seq, rt, t, diff, start, end in rows("arrivals"):
        assert int(t) - int(rt) == int(diff) and float(start) >= 0 and float(end) <= 0
    for x in rows("incidents"):
        assert x[-2:] == ["True", "True"]
    issues = rows("issues")
    assert codes == {x["问题"] for x in ledger} - {"—"}
    for a in issues:
        for evidence in a[-1].split():
            if "/" not in evidence:
                assert (OUT / evidence).exists()
    dbhash = {p.name: digest(p) for p in DBS}
    assert dbhash == load("database-sha256.json")
    assert all(digest(ROOT / f) == sha for f, _, sha in rows("sources"))

    def counts_of(entries):
        return dict(collections.Counter(entries))

    def split(group):
        return counts_of(r["状态"] for r in ledger if r["ID"].startswith(group))

    result = dict(
        base=subprocess.check_output(
            ["git", "rev-parse", "--short", "HEAD"], cwd=ROOT, text=True
        ).strip(),
        sources=len(rows("sources")),
        pages=len(pages),
        js_sites=len(sites),
        public_controls=len(control),
        metric_occurrences=sum(counts.values()),
        unique_display_slots=sum(len(x) for x in nominal.values()),
        registered=len(rows("registry")),
        conditional=len(candidates),
        ledger=len(ledger),
        outstanding=write_pending(ledger),
        status=counts_of(r["状态"] for r in ledger),
        visible_status=split("ui."),
        raw_status=split("raw."),
        issue_status=counts_of(x[2] for x in issues),
        severity=counts_of(x[1] for x in issues),
        bugs=counts_of(x[1] for x in issues if x[2] == "CONFIRMED_BUG"),
        coverage_errors=0,
        database_hashes_unchanged=len(dbhash),
        independent_display=len(rows("display")),
        compound_and_text=len(rows("bindings")),
        curves=len(rows("plots")),
        curve_points=sum(int(row[3]) for row in rows("plots")),
        split_vision_receipt=sum(int(row[3]) != 0 for row in rows("arrivals")),
    )
    save("reverse.json", result)
    print(result)


if __name__ == "__main__":
    main()
