"""Hash original latency output on an immutable set of legacy databases.

Run once per source tree in separate interpreters so imports cannot be shared.
Only the newly added integrity field is excluded from the comparison.
"""

import argparse
from contextlib import closing
import hashlib
import json
from pathlib import Path
import sqlite3
import sys


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("root", type=Path, help="RobotScope source directory")
    p.add_argument("archive", type=Path, help="Directory with closed .sqlite histories")
    a = p.parse_args()
    sys.path.insert(0, str(a.root.resolve() / "server"))
    import profiler

    count = 0
    for path in sorted(a.archive.glob("*.sqlite")):
        with closing(sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True)) as con:
            con.execute("BEGIN")
            for key in con.execute("SELECT session,device,instance FROM devices ORDER BY 1,2,3"):
                for axis in ("event", "received"):
                    args = dict(zip(("session", "device", "instance"), key), axis=axis)
                    result = profiler.profile(con, args)
                    result.pop("integrity", None)
                    raw = json.dumps(result, sort_keys=True, separators=(",", ":")).encode()
                    print(
                        path.name,
                        axis,
                        len(result["groups"]),
                        len(result.get("points", [])),
                        hashlib.sha256(raw).hexdigest(),
                    )
                    count += 1
    if not count:
        p.error("no archived device profiles found")


if __name__ == "__main__":
    main()
