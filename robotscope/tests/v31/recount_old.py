"""Rerun the previous independent audit against the revised historical contract."""

import json
import runpy
import subprocess
import sys

from board_check import OUT, ROOT, WORK, base

# isort: split
import ranges
import recount
import service
from base import digest, rows


def historical(db):
    data = service.raw(db)
    for record in data:
        n = record["data"]["hardware"]["npu"]
        assert n["load_pct"] == 100 and n["name"] == "27700000.npu" and "quality_version" not in n
        n.update(
            legacy_reported_pct=100,
            load_pct=None,
            quality="legacy_unreliable",
            reason="历史负载不可用，旧版 RK3576 调频读数不代表忙碌率",
            max_core_pct=None,
        )
    return data


def main():
    hashes = json.loads((OUT / "baseline.json").read_text())
    assert all(digest(ROOT / k) == v for k, v in hashes.items())
    print("preserved baseline", len(hashes))
    ast = WORK / "sites.mjs"
    ast.write_text((ROOT / "audit/sites.mjs").read_text().replace('"docs/audit/"', '"docs/v3.1/"'))
    subprocess.run(["node", ast], cwd=ROOT, check=True)
    recount.raw = historical
    ranges.raw = historical
    ranges.packed = lambda path: packed_legacy(WORK / "branch.html")
    recount.main()
    ranges.main()
    for name in ("statistics", "weighted", "ranges"):
        failures = [x[:4] for x in rows(name) if x[-1] not in ("相符", "True")]
        print(name, len(rows(name)), len(failures), failures[:3])
        assert not failures
    if "--extended" in sys.argv:
        original = base.load
        base.load = lambda name: (
            json.loads((ROOT / "docs/audit" / name).read_text())
            if name == "driver.json"
            else original(name)
        )
        runpy.run_path(str(ROOT / "audit/database.py"), run_name="__main__")


packed_legacy = ranges.packed
if __name__ == "__main__":
    main()
