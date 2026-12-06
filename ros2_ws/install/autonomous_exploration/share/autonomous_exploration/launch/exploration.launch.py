"""Start exploration using measured IMU heading and body-frame wheel travel."""
import os
import uuid

import yaml
from ament_index_python.packages import get_package_share_directory
from launch import LaunchDescription
from launch.actions import DeclareLaunchArgument, OpaqueFunction
from launch.conditions import IfCondition
from launch.substitutions import LaunchConfiguration
from launch_ros.actions import Node


def nodes(context, share):
    path = LaunchConfiguration("params_file").perform(context)
    with open(path, encoding="utf-8") as stream:
        params = yaml.safe_load(stream)
    settings = dict(params.get("/**", {}).get("ros__parameters", {}))
    for name in ("autonomous_exploration", "/autonomous_exploration"):
        settings.update(params.get(name, {}).get("ros__parameters", {}))
    frame = settings.get("fixed_frame", "odom")
    actions = []
    use_imu = LaunchConfiguration("localization").perform(context) == "imu"
    if use_imu:
        inputs = {key: settings[key] for key in
                  ("base_frame", "odom_topic", "imu_topic", "bridge_node", "use_sim_time")
                  if key in settings}
        local_frame = "exploration_imu_odom_" + uuid.uuid4().hex[:12]
        inputs.update(wheel_frame=frame, local_frame=local_frame)
        actions.append(Node(package="autonomous_exploration", executable="imu_odometry.py",
                            output="screen", parameters=[inputs]))
        frame = local_frame
    actions.append(Node(package="autonomous_exploration", executable="exploration_node",
                        name="autonomous_exploration", output="screen",
                        parameters=[path, {"fixed_frame": frame, "use_imu_odometry": use_imu}]))
    actions.append(Node(condition=IfCondition(LaunchConfiguration("rviz")), package="rviz2",
                        executable="rviz2", arguments=["-d", os.path.join(share, "rviz", "exploration.rviz"),
                                                       "-f", frame], output="screen",
                        parameters=[{"use_sim_time": True}]))
    return actions


def generate_launch_description():
    share = get_package_share_directory("autonomous_exploration")
    return LaunchDescription([
        DeclareLaunchArgument("params_file", default_value=os.path.join(share, "config", "exploration.yaml")),
        DeclareLaunchArgument("rviz", default_value="false"),
        DeclareLaunchArgument("localization", default_value="imu", choices=["imu", "wheel"]),
        OpaqueFunction(function=nodes, args=[share]),
    ])
