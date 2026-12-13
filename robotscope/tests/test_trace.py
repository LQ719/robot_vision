import os
import sys
import unittest
import subprocess
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from urllib.parse import urlencode
from unittest.mock import patch
import test_integration as base
from test_storage import wait_for

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from tracing import Publisher, new_id
import traces


class Trace(unittest.TestCase):
    setUp = base.Integration.setUp
    tearDown = base.Integration.tearDown
    enter_temp = base.Integration.enter_temp
    launch = base.Integration.launch
    start_server = base.Integration.start_server
    get = base.Integration.get

    def test_lifecycle(self):
        with patch.dict(os.environ, ROBOTSCOPE_TRACE="rs-" + new_id()):
            service = self.start_server()
            agent = self.launch(
                base.BIN / "robotscope-agent",
                "--port",
                self.port,
                "--device",
                "board",
                "--interval-ms",
                200,
            )
            wait_for(lambda: self.get("records?kind=sample"))
            sample = self.get("records?kind=sample")[0]
            scope = urlencode({k: sample[k] for k in ("device", "instance", "session")})
            pub = Publisher()
            trace = new_id()
            for name in ("child", "child", "root"):
                pub.record(
                    trace,
                    "test",
                    name,
                    1,
                    10,
                    30,
                    {},
                    None if name == "root" else "root",
                    name,
                )
            pub.close()
            self.assertFalse(pub.worker.is_alive())
            self.assertEqual(pub.dropped, 0)
            subprocess.run([base.BIN / "probe-test"], check=True)

            def rows():
                return self.get("traces?" + scope)

            wait_for(lambda: len(rows()) == 4)
            result = self.get("traces?" + scope + "&trace=" + trace)
            self.assertTrue(result["complete"])
            self.assertEqual(len(result["spans"]), 2)
            self.assertFalse(
                traces.reconstruct([r for r in rows() if r["stage"] == "child"])[
                    "complete"
                ]
            )
            self.assertEqual(self.get("traces?" + scope + "&instance=other"), [])
            self.assertEqual(len([s for s in rows() if s["pipeline"] == "control"]), 2)
            agent.terminate()
            self.assertEqual(agent.wait(5), 0)
            service.terminate()
            self.assertEqual(service.wait(6), 0)
            self.start_server(True)
            self.assertEqual(len(rows()), 4)

    def test_agent_restart_same_name_and_concurrent_queries(self):
        service = self.start_server()
        identities = set()

        def launch():
            agent = self.launch(
                base.BIN / "robotscope-agent",
                "--port",
                self.port,
                "--device",
                "shared",
                "--interval-ms",
                400,
            )

            def instances():
                return {
                    r["instance"]
                    for r in self.get("records?kind=sample")
                    if r["device"] == "shared"
                }

            wait_for(lambda: instances() - identities)
            identities.update(instances())
            return agent

        a, b = launch(), launch()
        a.terminate()
        self.assertEqual(a.wait(5), 0)
        c = launch()
        self.assertEqual(len(identities), 3)
        sid = self.get("status")["session"]

        def lookup(ident):
            query = urlencode(dict(session=sid, device="shared", instance=ident))
            rows = self.get("records?kind=sample&" + query)
            self.assertTrue(rows)
            self.assertEqual({r["instance"] for r in rows}, {ident})
            self.assertEqual(self.get("profile?" + query)["groups"], [])

        with ThreadPoolExecutor(max_workers=8) as pool:
            list(pool.map(lookup, sorted(identities) * 16))
        for proc in (b, c, service):
            proc.terminate()
            self.assertEqual(proc.wait(7), 0)

    def test_disabled_and_loss(self):
        p = Publisher("")
        with p.span("t", "test", "s", 1) as ident:
            self.assertIsNone(ident)
        self.assertEqual(p.buf.qsize(), 0)
        p = Publisher("absent-" + new_id(), 2)
        for i in range(100):
            with p.span(new_id(), "test", "s", i):
                pass
        p.close()
        self.assertEqual(p.dropped, 100)


if __name__ == "__main__":
    unittest.main()
