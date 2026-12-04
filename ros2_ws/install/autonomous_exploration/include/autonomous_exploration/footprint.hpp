#pragma once
#include "autonomous_exploration/types.hpp"
namespace ae {
// 解析 robot_description 全部碰撞体，在 base_link 坐标系下计算横向宽度和安全转动半径。
Footprint footprintFromUrdf(const std::string& xml, const std::string& base);
}  // namespace ae
