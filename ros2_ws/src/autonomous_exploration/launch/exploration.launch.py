"""Start exploration using measured IMU heading and body-frame wheel travel."""
import os
import sys
import uuid
from pathlib import Path

import yaml
from ament_index_python.packages import get_package_prefix, get_package_share_directory
from launch import LaunchDescription
from launch.actions import DeclareLaunchArgument, ExecuteProcess, OpaqueFunction
from launch.conditions import IfCondition
from launch.substitutions import LaunchConfiguration
from launch_ros.actions import Node


# Launch 参数在运行时才取值。先合并通用与节点专属配置，再据此选择定位与相机进程。
def nodes(context, share):
    path = LaunchConfiguration("params_file").perform(context)
    with open(path, encoding="utf-8") as stream:
        params = yaml.safe_load(stream)
    settings = dict(params.get("/**", {}).get("ros__parameters", {}))
    for name in ("autonomous_exploration", "/autonomous_exploration"):
        settings.update(params.get(name, {}).get("ros__parameters", {}))
    frame = settings.get("fixed_frame", "odom")
    actions = []
    semantic = LaunchConfiguration("semantics").perform(context) == "true"
    use_imu = LaunchConfiguration("localization").perform(context) == "imu"
    if use_imu:
        inputs = {key: settings[key] for key in
                  ("base_frame", "odom_topic", "imu_topic", "bridge_node", "use_sim_time")
                  if key in settings}
        local_frame = "exploration_imu_odom_" + uuid.uuid4().hex[:12]
        # 每次启动产生独立的定位坐标系，避免上一趟的变换被新任务误用。
        inputs.update(wheel_frame=frame, local_frame=local_frame)
        actions.append(Node(package="autonomous_exploration", executable="imu_odometry.py",
                            output="screen", parameters=[inputs]))
        frame = local_frame
    actions.append(Node(package="autonomous_exploration", executable="exploration_node",
                        name="autonomous_exploration", output="screen",
                        sigterm_timeout="30",
                        parameters=[path, {"fixed_frame": frame, "use_imu_odometry": use_imu,
                                           "room_semantics": semantic,
                                           "record_decisions": LaunchConfiguration("record_decisions").perform(context) == "true",
                                           "visual_survey": semantic and LaunchConfiguration("visual_survey").perform(context) == "true"}]))
    if semantic:
        actions.append(Node(package="autonomous_exploration", executable="semantic_map.py", output="screen",
                            additional_env={"OPENBLAS_NUM_THREADS": "1", "OMP_NUM_THREADS": "1"}))
        executable = Path(get_package_prefix("autonomous_exploration")) / "lib/autonomous_exploration/semantic_camera.py"
        actions.append(ExecuteProcess(cmd=[
            LaunchConfiguration("vision_python"), str(executable),
            "--config", LaunchConfiguration("semantic_config"),
            "--profile", LaunchConfiguration("vision_model"), "--backend", LaunchConfiguration("vision_backend"),
            "--scan", settings.get("scan_topic", "/scan"), "--base", settings.get("base_frame", "base_link"),
            "--odom", "/exploration/imu_odom" if use_imu else settings.get("odom_topic", "/odom")],
            name="room_semantics", output="screen",
            additional_env={"OPENBLAS_NUM_THREADS": "1", "OMP_NUM_THREADS": "1"}))
    actions.append(Node(condition=IfCondition(LaunchConfiguration("rviz")), package="rviz2",
                        executable="rviz2", arguments=["-d", os.path.join(share, "rviz", "exploration.rviz"),
                                                       "-f", frame], output="screen",
                        parameters=[{"use_sim_time": True}]))
    return actions


# 默认同时开启室内识别与视觉补查。相机所用解释器需要包含对应的推理后端。
def generate_launch_description():
    share = get_package_share_directory("autonomous_exploration")
    python = next((str(p / ".venv/bin/python") for p in Path(share).parents
                   if (p / ".venv/bin/python").is_file()), sys.executable)
    return LaunchDescription([
        DeclareLaunchArgument("params_file", default_value=os.path.join(share, "config", "exploration.yaml")),
        DeclareLaunchArgument("rviz", default_value="false"),
        DeclareLaunchArgument("semantics", default_value="true", choices=["true", "false"]),
        DeclareLaunchArgument("record_decisions", default_value="false", choices=["true", "false"]),
        DeclareLaunchArgument("visual_survey", default_value="true", choices=["true", "false"]),
        DeclareLaunchArgument("vision_model", default_value="indoor", choices=["indoor", "coco"]),
        DeclareLaunchArgument("vision_backend", default_value="npu", choices=["npu", "cpu"]),
        DeclareLaunchArgument("vision_python", default_value=os.environ.get("VISION_PYTHON", python)),
        DeclareLaunchArgument("semantic_config", default_value=os.path.join(share, "config", "semantics.yaml")),
        DeclareLaunchArgument("localization", default_value="imu", choices=["imu", "wheel"]),
        OpaqueFunction(function=nodes, args=[share]),
    ])
