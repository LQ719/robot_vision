import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from feedback import Stop


class Feedback(unittest.TestCase):
    def test_confirmation(self):
        s = Stop("id", 20, "simulation", 0.025, 0.045, 10, 6, 0, 10)
        for token, t, v in (
            ("stray", 22, 0),
            ("id", 20, 0),
            ("id", 24, 0.1),
            ("id", 30, 0.02),
            ("id", 35, 0.025),
            ("id", 45, 0.01),
            ("id", 44, 0),
            ("id", 52, 0),
            ("id", 57, 0),
        ):
            self.assertFalse(s.observe(token, t, v, 0, True))
        self.assertTrue(s.observe("id", 62, 0.02, 0.04, True))
        self.assertEqual(
            {k: b - a for k, a, b in s.intervals()},
            dict(
                command_to_feedback=4,
                brake_decision_to_command=10,
                obstacle_to_stop=62,
                command_to_zero_velocity=42,
            ),
        )
        self.assertFalse(s.observe("id", 65, 0, 0, True))

    def test_missing(self):
        s = Stop("id", 0, "simulation", 0.025, 0.045, 10, 10)
        s.observe("id", 20, 0, 0, False)
        self.assertFalse(list(s.intervals()))


if __name__ == "__main__":
    unittest.main()
