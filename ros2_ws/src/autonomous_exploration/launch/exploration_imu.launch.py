"""Start the existing guarded DFS with wheel travel and measured IMU heading."""
import os
import uuid
import yaml
from ament_index_python.packages import get_package_share_directory
from launch import LaunchDescription
from launch.actions import DeclareLaunchArgument, OpaqueFunction
from launch.substitutions import LaunchConfiguration
from launch_ros.actions import Node


def nodes(context):
    path = LaunchConfiguration("params_file").perform(context)
    with open(path, encoding="utf-8") as f:
        settings = yaml.safe_load(f)["autonomous_exploration"]["ros__parameters"]
    inputs = {key: settings[key] for key in ("base_frame", "odom_topic", "imu_topic", "bridge_node", "use_sim_time")}
    # The initial wheel/IMU alignment is local to this launch, including its snapshots.
    frame = "exploration_imu_odom_" + uuid.uuid4().hex[:12]
    return [
        Node(package="autonomous_exploration", executable="imu_odometry.py", output="screen",
             parameters=[inputs, {"local_frame": frame, "wheel_frame": settings["fixed_frame"]}]),
        Node(package="autonomous_exploration", executable="exploration_node",
             name="autonomous_exploration", output="screen",
             parameters=[path, {"fixed_frame": frame, "use_imu_odometry": True}]),
    ]


def generate_launch_description():
    params = os.path.join(get_package_share_directory("autonomous_exploration"), "config", "exploration.yaml")
    return LaunchDescription([DeclareLaunchArgument("params_file", default_value=params),
                              OpaqueFunction(function=nodes)])
