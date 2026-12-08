#include <gtest/gtest.h>
#include "autonomous_exploration/footprint.hpp"

// 在 URDF 夹具中同时放入固定部件和可转动车轮，核对投影后的宽度与外接半径。
TEST(Footprint, IncludesFixedParentAndWheelProjection) {
  std::string model = R"(<robot name="trial">
<link name="body"><collision><geometry><box size=".4 .34 .1"/></geometry></collision></link>
<link name="base_link"/><joint name="base" type="fixed"><parent link="body"/><child link="base_link"/></joint>
<link name="wheel"><collision><origin rpy="1.57079632679 0 0"/><geometry><cylinder radius=".05" length=".04"/></geometry></collision></link>
<joint name="spin" type="continuous"><parent link="base_link"/><child link="wheel"/><origin xyz="0 .18 0"/><axis xyz="0 1 0"/></joint>
</robot>)";
  auto body = ae::footprintFromUrdf(model, "base_link");
  EXPECT_NEAR(body.width, .37, 1e-8);
  EXPECT_GE(body.radius, std::hypot(.2, .17) - 1e-9);
}
// 缺少可用的碰撞几何时应拒绝给出运动足迹。
TEST(Footprint, MissingGeometryDeniesMotion) {
  EXPECT_THROW(ae::footprintFromUrdf("<robot name='r'><link name='base_link'/></robot>", "base_link"),
               std::invalid_argument);
}
