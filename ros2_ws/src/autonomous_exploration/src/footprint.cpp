#include "autonomous_exploration/footprint.hpp"
#include <urdf/model.h>
#include <tf2/LinearMath/Transform.h>
#include <functional>
namespace ae {
namespace {
tf2::Transform convert(const urdf::Pose& p) {
  tf2::Quaternion q(p.rotation.x, p.rotation.y, p.rotation.z, p.rotation.w);
  if (q.length2() < 1e-8 || !std::isfinite(q.length2()))
    throw std::invalid_argument("URDF 姿态无效");
  q.normalize();
  return tf2::Transform(q, tf2::Vector3(p.position.x, p.position.y, p.position.z));
}
}  // namespace
// 读 URDF 中的碰撞几何，将各连杆尺寸换算到底盘坐标系，得到宽度和绕转动中心的外接半径。
Footprint footprintFromUrdf(const std::string& xml, const std::string& base) {
  urdf::Model model;
  if (!model.initString(xml))
    throw std::invalid_argument("robot_description 不是有效 URDF");
  auto base_link = model.getLink(base);
  if (!base_link)
    throw std::invalid_argument("URDF 中缺少 base_frame 对应的 link");
  double ymin = infinity, ymax = -infinity, radius = 0;
  int shapes = 0;
  // 逐形状累积最左、最右的投影和最大半径，包含底盘以外伸出的部件。
  auto include = [&](double min_y, double max_y, double r) {
    if (!std::isfinite(min_y) || !std::isfinite(max_y) || !std::isfinite(r))
      throw std::invalid_argument("碰撞形状尺寸无效");
    ymin = std::min(ymin, min_y);
    ymax = std::max(ymax, max_y);
    radius = std::max(radius, r);
    ++shapes;
  };
  std::function<void(urdf::LinkConstSharedPtr, tf2::Transform, bool)> visit;
  visit = [&](urdf::LinkConstSharedPtr link, tf2::Transform parent, bool movable) {
    for (const auto& collision : link->collision_array) {
      if (!collision || !collision->geometry)
        throw std::invalid_argument("缺少碰撞几何体");
      const auto t = parent * convert(collision->origin);
      const auto center = t.getOrigin();
      const auto basis = t.getBasis();
      const double xy = std::hypot(center.x(), center.y());
      switch (collision->geometry->type) {
        case urdf::Geometry::BOX: {
          if (movable)
            throw std::invalid_argument("可动关节上的盒体没有保守包络");
          auto box = std::dynamic_pointer_cast<urdf::Box>(collision->geometry);
          if (!box || box->dim.x <= 0 || box->dim.y <= 0 || box->dim.z <= 0)
            throw std::invalid_argument("盒体尺寸无效");
          double lo = infinity, hi = -infinity, r = 0;
          for (int sx : {-1, 1})
            for (int sy : {-1, 1})
              for (int sz : {-1, 1}) {
                auto v =
                    t * tf2::Vector3(sx * box->dim.x / 2, sy * box->dim.y / 2, sz * box->dim.z / 2);
                lo = std::min(lo, v.y());
                hi = std::max(hi, v.y());
                r = std::max(r, std::hypot(v.x(), v.y()));
              }
          include(lo, hi, r);
          break;
        }
        case urdf::Geometry::SPHERE: {
          auto s = std::dynamic_pointer_cast<urdf::Sphere>(collision->geometry);
          if (!s || s->radius <= 0)
            throw std::invalid_argument("球体尺寸无效");
          if (movable && collision->origin.position.x * collision->origin.position.x +
                                 collision->origin.position.y * collision->origin.position.y +
                                 collision->origin.position.z * collision->origin.position.z >
                             1e-10)
            throw std::invalid_argument("偏心可动碰撞体没有保守包络");
          include(center.y() - s->radius, center.y() + s->radius, xy + s->radius);
          break;
        }
        case urdf::Geometry::CYLINDER: {
          auto c = std::dynamic_pointer_cast<urdf::Cylinder>(collision->geometry);
          if (!c || c->radius <= 0 || c->length <= 0)
            throw std::invalid_argument("圆柱尺寸无效");
          if (movable) {
            const auto j = link->parent_joint;
            const auto& p = collision->origin.position;
            tf2::Vector3 axis(j->axis.x, j->axis.y, j->axis.z);
            const auto q = convert(collision->origin).getBasis().getColumn(2);
            if (axis.length2() < 1e-8 || std::abs(axis.normalized().dot(q)) < 0.999 ||
                p.x * p.x + p.y * p.y + p.z * p.z > 1e-10)
              throw std::invalid_argument("可动关节碰撞体不是同轴圆柱");
          }
          const double y_extent =
              c->radius * std::hypot(basis[1][0], basis[1][1]) + std::abs(basis[1][2]) * c->length / 2;
          // 外接半径使用严格上界，保证朝任意角度旋转时都有空间。
          include(center.y() - y_extent, center.y() + y_extent, xy + c->radius + c->length / 2);
          break;
        }
        default:
          throw std::invalid_argument("碰撞几何体需为盒体、球体或圆柱");
      }
    }
    for (const auto& child : link->child_links) {
      auto j = child->parent_joint;
      if (!j)
        throw std::invalid_argument("URDF 关节关系无效");
      bool rotates = j->type == urdf::Joint::CONTINUOUS || j->type == urdf::Joint::REVOLUTE;
      if (j->type != urdf::Joint::FIXED && !rotates)
        throw std::invalid_argument("不支持的可动关节类型");
      if (movable)
        throw std::invalid_argument("可动关节子树无法确定完整外形");
      visit(child, parent * convert(j->parent_to_joint_origin_transform), rotates);
    }
  };
  // 从整棵 URDF 的根递归，连同 base_frame 的固定祖先和旁支一起计入外形。
  tf2::Transform root_to_base;
  root_to_base.setIdentity();
  for (auto link = base_link; link->parent_joint; link = link->getParent()) {
    if (link->parent_joint->type != urdf::Joint::FIXED)
      throw std::invalid_argument("base_frame 的祖先含可动关节");
    root_to_base = convert(link->parent_joint->parent_to_joint_origin_transform) * root_to_base;
  }
  visit(model.getRoot(), root_to_base.inverse(), false);
  if (!shapes)
    throw std::invalid_argument("robot_description 没有碰撞几何体");
  Footprint result{ymax - ymin, radius};
  result.validate();
  return result;
}
}  // namespace ae
