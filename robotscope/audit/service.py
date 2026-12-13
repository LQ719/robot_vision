"""Isolate all HTTP tests in private temporary copies."""

import contextlib
import shutil
import socket
import subprocess
import sys
import time
import urllib.parse
import urllib.request

from base import DBS, ROOT, TMP, Path, get, json, read, save


def port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def api(url, endpoint, **params):
    path = url + "/api/" + endpoint + "?" + urllib.parse.urlencode(params)
    with urllib.request.urlopen(path, timeout=60) as f:
        return json.load(f)


def wait(url, p):
    for _ in range(160):
        if p.poll() != None:
            raise RuntimeError(p.returncode)
        try:
            return api(url, "status")
        except OSError:
            time.sleep(0.08)
    raise TimeoutError("waiting for isolated HTTP service")


@contextlib.contextmanager
def service(db):
    import tempfile

    with tempfile.TemporaryDirectory(dir=TMP) as d:
        target = Path(d) / db.name
        shutil.copyfile(db, target)
        http = port()
        url = "http://127.0.0.1:" + str(http)
        p = subprocess.Popen(
            [
                sys.executable,
                ROOT / "server/app.py",
                "--history",
                "--port",
                str(http),
                "--lab-root",
                ROOT / "docs/evidence/lab",
                "--db",
                target,
            ],
            stdout=subprocess.DEVNULL,
        )
        try:
            wait(url, p)
            yield url, target
        finally:
            p.terminate()
            p.wait(12)


def raw(db):
    with read(db) as c:
        return [
            json.loads(r[0])
            for r in c.execute(
                "select payload from records where kind='sample' order by received_ms,id"
            )
        ]


def key(r):
    return {k: r[k] for k in ["session", "device", "instance"]}


def validate(path):
    with service(path) as (url, copy), read(path) as con:
        counts = con.execute(
            "select count(*) from records where kind='sample'"
        ).fetchone()[0]
        r = json.loads(
            con.execute(
                "select payload from records where kind='sample' order by received_ms desc,id desc limit 1"
            ).fetchone()[0]
        )
        q = key(r)
        res = api(url, "sessions", stats=1)[0]
        assert counts == res["samples"]
        data = api(url, "window", **q, limit=96)["records"]
        assert data[-1] == r
        for row in data:
            found = con.execute(
                "select payload from records where session=? and id=?",
                (q["session"], row["id"]),
            ).fetchone()[0]
            assert json.loads(found) == row
        bad = []
        for field in q:
            other = dict(q, **{field: "audit-no-such-key"})
            for ep in [
                "window",
                "events",
                "incidents",
                "summary",
                "profile",
                "traces",
                "artifacts",
            ]:
                obj = api(url, ep, **other)
                if isinstance(obj, dict):
                    obj = obj["records" if ep == "window" else "groups"]
                if obj:
                    bad.append([field, ep])
        assert (
            len(api(url, "events", **q, limit=100))
            == con.execute("select count(*) from events").fetchone()[0]
        )
        inc = api(url, "incidents", **q, context=1)
        irows = 0
        for i in inc:
            evidence = api(url, "incident", **q, id=i["incident_id"], limit=10)
            assert evidence
            irows += 1
        timeline = api(url, "timeline", **q)
        assert timeline["samples"] == counts
        assert sum(b["samples"] for b in timeline["bins"]) == counts
        return dict(
            samples=counts,
            exact_payloads=len(data),
            wrong_scope_queries=21,
            unexpected=bad,
            incidents=irows,
            gaps=timeline["gap_count"],
            last_mem=r["data"]["system"]["mem_pct"],
            npu=get(r["data"], "hardware.npu.load_pct"),
        )


if __name__ == "__main__":
    alltests = {}
    for p in DBS:
        print(p.name, flush=True)
        alltests[p.name] = validate(p)
        print(alltests[p.name], flush=True)
        save("http.json", alltests)
