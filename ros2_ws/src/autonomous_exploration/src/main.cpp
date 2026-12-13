#include "profile.hpp"
#include "autonomous_exploration/ros_node.hpp"
// 这个进程把 ROS 消息接到探索算法。构造节点后先等待，任务由 /exploration/start 接管。
int main(int argc, char** argv) {
  ae::profile::initialize();
  rclcpp::init(argc, argv);
  try {
    auto node = std::make_shared<ae::ExplorationNode>();
    // 四个执行器线程调度回调组，耗时的地图更新还由节点自有的工作线程处理。
    rclcpp::executors::MultiThreadedExecutor executor(rclcpp::ExecutorOptions(), 4);
    auto context = node->get_node_base_interface()->get_context();
    // 回调只保存弱引用。退出时若节点仍在，就在 ROS 上下文失效前停止接受运动指令。
    std::weak_ptr<ae::ExplorationNode> weak = node;
    auto stop = context->add_pre_shutdown_callback([weak]() {
      if (auto live = weak.lock())
        live->quiesce();
    });
    executor.add_node(node);
    executor.spin();
    executor.remove_node(node);
    context->remove_pre_shutdown_callback(stop);
    node.reset();
  } catch (const std::exception& e) {
    RCLCPP_FATAL(rclcpp::get_logger("autonomous_exploration"), "%s", e.what());
    rclcpp::shutdown(); 
    return 1;
  }
  rclcpp::shutdown();
  return 0;
}
