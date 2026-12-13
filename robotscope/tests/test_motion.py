from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "server"))
from motion import overlap


class Motion(unittest.TestCase):
    def test_associate(self):
        a = dict(
            session_id="a",
            device_id="d",
            agent_instance="b",
            process_instance_id="p",
            span_id="s",
            trace_id="c",
            pipeline="control",
            stage="execution",
            start_ns=10,
            end_ns=14,
        )
        b = dict(
            a, pipeline="planning", stage="worker", start_ns=9, end_ns=11, trace_id="p", span_id="w"
        )
        self.assertEqual(overlap([b, a]), {"s": "p"})
        for delta in (
            dict(session_id="x"),
            dict(device_id="x"),
            dict(process_instance_id="x"),
            dict(agent_instance="x"),
            dict(end_ns=10),
            dict(start_ns=14, end_ns=20),
        ):
            self.assertEqual(overlap([a, dict(b, **delta)]), {})


if __name__ == "__main__":
    unittest.main()
