"""On loopback inspect the transaction after merging the original RSCP Hello."""

import contextlib
import socket
import subprocess
import sys
import tempfile
import threading
import time

from base import ROOT, TMP, Path, json, read, save
from board import serve
from service import api, port, wait


def run():
    with tempfile.TemporaryDirectory(dir=TMP) as work, contextlib.ExitStack() as stack:
        db = Path(work) / "live.sqlite"
        http, tc = port(), port()
        while http == tc:
            tc = port()

        def start(*args):
            p = subprocess.Popen(
                args, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL
            )

            def close():
                if p.poll() is None:
                    p.terminate()
                    p.wait(12)

            stack.callback(close)
            return p

        url = "http://127.0.0.1:" + str(http)
        server = start(
            sys.executable,
            ROOT / "server/app.py",
            "--db",
            db,
            "--port",
            str(http),
            "--telemetry-port",
            str(tc),
            "--receiver",
            TMP / "build/robotscope-receiver",
        )
        state = wait(url, server)
        sock = stack.enter_context(socket.socket())
        sock.bind(("127.0.0.1", 0))
        sock.listen()
        wire = {}
        threading.Thread(target=serve, args=(sock, tc, wire), daemon=True).start()
        agent = start(
            TMP / "build/robotscope-agent",
            "--port",
            str(sock.getsockname()[1]),
            "--device",
            "audit-handshake",
        )
        time.sleep(6.5)
        agent.terminate()
        agent.wait(12)
        time.sleep(0.65)
        response = api(url, "window", session=state["session"], limit=50)["records"]
        server.terminate()
        server.wait(12)
        with read(db) as c:
            rows = [
                json.loads(r[0])
                for r in c.execute(
                    "select payload from records where kind='sample' order by seq"
                )
            ]
        assert rows and rows == response
        matches = 0
        for s in rows:
            a = dict(wire[s["seq"]])
            a.setdefault("metadata", wire["hello"]["metadata"])
            matches += int(
                a == s["data"]
                and s["instance"] == wire["hello"]["instance"]
                and s["device"] == wire["hello"]["device"]
            )
        save(
            "handshake.json",
            dict(
                samples=len(rows),
                matches=matches,
                api_equal=len(response),
                explicit=sum("metadata" in wire[s["seq"]] for s in rows),
            ),
        )
        assert matches == len(rows)


if __name__ == "__main__":
    run()
