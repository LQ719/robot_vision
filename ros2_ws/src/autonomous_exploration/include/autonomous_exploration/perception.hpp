#pragma once
#include "autonomous_exploration/navigation.hpp"
namespace ae {
// 局部扫描和地图使用 odom 坐标。签名按世界方向分箱，比较时不受机器人航向影响。
// 从已投影的扫描和地图提取节点特征、通道和观察位置，供 Explorer 决策。
Signature signature(const Scan&, const Grid&, const Config&);
std::vector<Entrance> detectEntrances(const Scan&, const Grid&, const Config&);
double visibleGain(const Grid&, Point, const Config&);
std::optional<Point> findObservation(const Grid&, const Scan&, const Config&,
                                     const std::vector<double>&);
double signatureDifference(const Signature&, const Signature&);
}  // namespace ae
