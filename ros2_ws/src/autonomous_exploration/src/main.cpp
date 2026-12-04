#include "autonomous_exploration/ros_node.hpp"
int main(int argc, char** argv) {
  rclcpp::init(argc, argv);
  try {
    auto node = std::make_shared<ae::ExplorationNode>();
    rclcpp::executors::MultiThreadedExecutor executor(rclcpp::ExecutorOptions(), 4);
    auto context = node->get_node_base_interface()->get_context();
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
