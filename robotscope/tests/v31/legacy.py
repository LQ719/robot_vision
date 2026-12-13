"""Verify all five archived databases using immutable, read-only connections."""

import hashlib
import json
import sqlite3
import sys
from contextlib import closing
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "server"))
from correlation import snapshots
from distributions import samples
from observations import measurements
from query import query


def main():
    total = 0
    for name, sha in json.loads((ROOT / "docs/audit/database-sha256.json").read_text()).items():
        db = ROOT / "data" / name
        if not db.exists():
            db = db.parent / "v3-acceptance-20261213" / name
        assert hashlib.sha256(db.read_bytes()).hexdigest() == sha
        wal = Path(str(db) + "-wal")
        assert not wal.exists() or wal.stat().st_size <= 32
        n = 0
        with closing(sqlite3.connect(db.as_uri() + "?mode=ro&immutable=1", uri=True)) as con:
            con.row_factory = sqlite3.Row
            for (payload,) in con.execute("select payload from records where kind='sample'"):
                d = json.loads(payload)["data"]
                assert d["hardware"]["npu"]["load_pct"] == 100
                assert measurements(d).get("npu") is None, name
                n += 1
            assert all(v[-1] is None for v in samples(con, "1", [], "npu"))
            for row in con.execute("select session,device,instance from devices"):
                q = dict(row)
                win = query(con, "window", q)
                for item in win["records"]:
                    a = item["data"]["hardware"]["npu"]
                    assert (
                        a["quality"] == "legacy_unreliable"
                        and a["load_pct"] is None
                        and a["hz"] == 950000000
                    )
                assert all(i["npu"] is None for i in snapshots(con, q)[0])
        print(name, n, sha, "PASS")
        total += n
    assert total == 20156


if __name__ == "__main__":
    main()
