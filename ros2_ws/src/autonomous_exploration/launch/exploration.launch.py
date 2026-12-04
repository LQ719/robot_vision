from launch import LaunchDescription
from launch.actions import DeclareLaunchArgument
from launch.conditions import IfCondition
from launch.substitutions import LaunchConfiguration
from launch_ros.actions import Node
from ament_index_python.packages import get_package_share_directory
import os


def generate_launch_description():
    share = get_package_share_directory("autonomous_exploration")
    params = os.path.join(share, "config", "exploration.yaml")
    config = os.path.join(share, "rviz", "exploration.rviz")
    return LaunchDescription([
        DeclareLaunchArgument("params_file", default_value=params),
        DeclareLaunchArgument("rviz", default_value="false"),
        Node(
            package="autonomous_exploration",
            executable="exploration_node",
            name="autonomous_exploration",
            output="screen",
            parameters=[LaunchConfiguration("params_file")],
        ),
        Node(
            condition=IfCondition(LaunchConfiguration("rviz")),
            package="rviz2",
            executable="rviz2",
            arguments=["-d", config],
            parameters=[{"use_sim_time": True}],
            output="screen",
        ),
    ])
