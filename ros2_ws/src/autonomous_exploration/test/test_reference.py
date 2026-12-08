"""用可手算的小型刚体变换验证离线评价器的分母、图像行序与阈值。"""
from pathlib import Path
import tempfile
import unittest

import numpy as np
from PIL import Image
import yaml
from evaluate_map import Raster, evaluate, line_free, observable_free


class ReferenceTest(unittest.TestCase):
    # 设置旋转的参考栅格并包含图外区域，检验配准后自由、未知等计数是否正确。
    def test_rotated_reference_includes_unknown_and_outside(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            def write(name, cells, origin):
                Image.fromarray(np.asarray(cells, dtype=np.uint8)[::-1]).save(root / (name + ".pgm"))
                meta = dict(image=name + ".pgm", resolution=1., origin=origin, negate=0,
                            occupied_thresh=.65, free_thresh=.196)
                path = root / (name + ".yaml")
                path.write_text(yaml.safe_dump(meta))
                return Raster(path)
            world = write("world", np.full((5, 6), 254), [8., 11., np.pi / 2])
            estimated = write("estimate", [[254, 254, 254], [254, 205, 0]], [0., 0., 0.])
            trajectory = root / "truth.csv"
            trajectory.write_text("x_m,y_m\n6.5,12.5\n6.5,13.5\n")
            stats, _ = evaluate(world, world, estimated, (6.5, 12.5), (8., 11., np.pi / 2), .2, 8., trajectory)
            self.assertEqual(stats["reachable_free_cells"], 30)
            self.assertEqual(stats["correctly_mapped_reachable_cells"], 4)
            self.assertAlmostEqual(stats["robot_center_coverage"], 2/30)
            self.assertEqual(stats["observable_free_cells"], 30)
            self.assertEqual(stats["observed_free_cells"], 4)
            self.assertEqual(stats["outside_estimate_cells"], 24)
            self.assertEqual(stats["observable_unknown_cells"], 25)
            self.assertEqual(stats["observable_marked_occupied_cells"], 1)

    # 在遮挡后放置不相连自由区，检查覆盖分母只包含可观测部分。
    def test_occluded_disconnected_free_space_is_excluded(self):
        free = np.ones((7, 9), dtype=bool)
        free[:, 4] = False
        centers = np.zeros_like(free)
        centers[3, 2] = True
        visible = observable_free(free, centers, 20)
        self.assertEqual(visible.sum(), 28)
        free[3, 4] = True
        visible = observable_free(free, centers, 20)
        self.assertTrue(visible[3, 7])
        self.assertFalse(visible[0, 5])
        self.assertFalse(line_free(np.array([[True, False], [False, True]]), 0, 0, 1, 1))


if __name__ == "__main__":
    unittest.main()
