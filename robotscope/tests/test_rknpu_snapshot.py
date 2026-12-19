"""Use a fake subprocess to exercise slow reads without requesting additional permissions."""
import subprocess
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).parents[1] / "scripts"))
import rknpu_snapshot as sampler


class RknpuSnapshot(unittest.TestCase):
    @patch("rknpu_snapshot.subprocess.Popen")
    def test_slow_read_is_discarded_then_next_capture_succeeds(self, popen):
        child = popen.return_value.__enter__.return_value
        child.returncode = 0
        child.communicate.side_effect = [
            subprocess.TimeoutExpired("cat", 2), ("old", None),
            ("NPU load:  Core0:  3%, Core1:  1%,\n", None),
        ]
        self.assertIsNone(sampler.read_load(True))
        self.assertEqual(sampler.read_load(True), "NPU load:  Core0:  3%, Core1:  1%,")
        child.kill.assert_not_called()
        self.assertEqual(popen.call_args.args[0], [
            "sudo", "-n", "--", "/usr/bin/cat", "/sys/kernel/debug/rknpu/load",
        ])

    @patch("rknpu_snapshot.subprocess.Popen")
    def test_denial_does_not_manufacture_zero(self, popen):
        child = popen.return_value.__enter__.return_value
        child.returncode = 1
        child.communicate.return_value = ("", None)
        with self.assertRaises(subprocess.CalledProcessError):
            sampler.read_load(True)


if __name__ == "__main__":
    unittest.main()
