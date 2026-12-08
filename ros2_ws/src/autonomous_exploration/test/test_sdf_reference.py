"""校验离线 SDF 真值的位姿和高度截取。"""
import math
import unittest
import xml.etree.ElementTree as ET

import numpy as np
from reference_from_sdf import compose, geometries, mask, vertical


class SdfReferenceTest(unittest.TestCase):
    # 同时旋转模型与连杆，可以暴露只应用一层变换造成的栅格错位。
    def test_rotated_link_uses_model_and_link_transforms(self):
        model = ET.fromstring("""
        <model name="sample">
          <pose>1 2 0 0 0 1.5707963267948966</pose>
          <link name="wall">
            <pose>1 0 .5 0 0 0</pose>
            <collision name="solid">
              <geometry><box><size>2 .4 1</size></box></geometry>
            </collision>
          </link>
        </model>
        """)
        name, shape, size, position = next(geometries(model, (0, 0, 0, 0), "collision"))
        self.assertEqual(name, "wall")
        self.assertAlmostEqual(position[0], 1)
        self.assertAlmostEqual(position[1], 3)
        self.assertEqual(vertical(shape, size, position), (0, 1))
        inside = mask(shape, size, position, np.array([1., 1., 1.5]), np.array([3., 3.9, 3.]))
        np.testing.assert_array_equal(inside, [True, True, False])

    # 用圆柱和嵌套位姿检查截面采样与层级坐标组合。
    def test_cylinder_and_nested_pose(self):
        position = compose((2, 3, .1, math.pi / 2), (1, 0, .4, 0))
        self.assertAlmostEqual(position[0], 2)
        self.assertAlmostEqual(position[1], 4)
        self.assertEqual(vertical("cylinder", (.2, .4), position), (.3, .7))
        inside = mask("cylinder", (.2, .4), position, np.array([2., 2.3]), np.array([4., 4.]))
        np.testing.assert_array_equal(inside, [True, False])


if __name__ == "__main__":
    unittest.main()
