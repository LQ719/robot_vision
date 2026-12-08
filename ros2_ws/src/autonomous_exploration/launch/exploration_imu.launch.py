"""Compatibility entry point for exploration with an IMU heading."""
import os
from ament_index_python.packages import get_package_share_directory
from launch import LaunchDescription
from launch.actions import IncludeLaunchDescription
from launch.launch_description_sources import PythonLaunchDescriptionSource


# 复用主启动文件，只覆盖定位方式，让 IMU 入口与默认探索共享其余参数。
def generate_launch_description():
    path = os.path.join(get_package_share_directory("autonomous_exploration"),
                        "launch", "exploration.launch.py")
    return LaunchDescription([IncludeLaunchDescription(PythonLaunchDescriptionSource(path),
                                                       launch_arguments={"localization": "imu"}.items())])
