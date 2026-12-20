"""启动自主探索节点，并按配置选择定位来源、室内识别和 RViz。"""

import errno
import json
import socket
import subprocess
import os  # 拼接安装目录中的资源路径，并读取环境变量。
import sys  # sys.executable 是运行当前启动文件的 Python 解释器。
import uuid  # 为每次启动的融合定位坐标系生成独立的名称。
from pathlib import Path  # 按目录层级查找视觉脚本和虚拟环境。

import yaml  # 读取 ROS 2 参数文件中的话题名、坐标系名等配置。
# 通过 ament 索引定位包的安装前缀和共享资源目录，兼容不同工作区的安装位置。
from ament_index_python.packages import get_package_prefix, get_package_share_directory

# 启动动作保存在 LaunchDescription 中。Node 启动 ROS 节点，ExecuteProcess 可指定外部解释器。
from launch import LaunchDescription
from launch.actions import DeclareLaunchArgument, ExecuteProcess, OpaqueFunction
from launch.conditions import IfCondition  # 根据启动参数决定是否执行某个动作。
from launch.substitutions import LaunchConfiguration  # 在启动上下文中读取参数的实际值。
from launch_ros.actions import Node


def rk3576_affinity(context):
    """Only split workloads on an unrestricted 4+4 RK3576 board."""
    if LaunchConfiguration("rk3576_affinity").perform(context) == "off":
        return False
    try:
        return (os.access("/usr/bin/taskset", os.X_OK)
                and b"rockchip,rk3576" in Path("/proc/device-tree/compatible").read_bytes().split(b"\0")
                and os.sched_getaffinity(0) == set(range(8)))
    except (AttributeError, OSError):
        return False


def reserve_domain(context):
    # 本包的三种模式共用全局控制话题和服务。Linux 抽象套接字在进程退出时自动释放，
    # 即使两个终端同时启动，也能在任何子进程发布 TF、地图或速度之前确定唯一实例。
    domain = int(context.environment.get("ROS_DOMAIN_ID") or "0")
    guard = socket.socket(socket.AF_UNIX, socket.SOCK_DGRAM)
    try:
        guard.bind(f"\0autonomous_exploration.domain.{domain}")
    except OSError as exc:
        guard.close()
        if exc.errno != errno.EADDRINUSE:
            raise
        raise RuntimeError(
            f"本机 ROS_DOMAIN_ID={domain} 已有探索程序，拒绝重复启动。"
            "请用 ros2 topic info /cmd_vel -v 和 ros2 topic echo /exploration/status --once "
            "检查现有实例。切换定位模式前请先停稳并退出原 launch。"
        ) from None
    # 需要在所有子进程退出前持有，不能在收到第一个退出信号时提前释放。
    context.extend_globals({f"_exploration_guard_{domain}": guard})


# OpaqueFunction 在启动参数就绪后调用此函数。context 提供参数值，share 指向包的共享资源目录。
def nodes(context, share):
    reserve_domain(context)
    # perform(context) 解析用户选定的 YAML 路径，再将文件内容读成 Python 字典。
    path = LaunchConfiguration("params_file").perform(context)
    with open(path, encoding="utf-8") as stream:
        params = yaml.safe_load(stream)

    # ROS 参数文件中的 /** 匹配所有节点。先取通用值，再用探索节点的同名参数覆盖。
    settings = dict(params.get("/**", {}).get("ros__parameters", {}))
    # 兼容带与不带前导斜杠的节点名。两种写法同时存在时，后读取的值优先。
    for name in ("autonomous_exploration", "/autonomous_exploration"):
        settings.update(params.get(name, {}).get("ros__parameters", {}))

    # 轮式定位直接沿用配置的固定坐标系，IMU 分支会把 frame 换成本次融合定位的坐标系。
    frame = settings.get("fixed_frame", "odom")
    actions = []  # 收集本次需要交给 ROS 2 Launch 执行的启动动作。
    # 命令行启动参数在此处是字符串，比较后得到供 Python 分支和 ROS 节点使用的布尔值。
    semantic = LaunchConfiguration("semantics").perform(context) == "true"
    localization = LaunchConfiguration("localization").perform(context)
    use_imu, use_slam = localization == "imu", localization == "slam"
    # NPU 推理的图像预处理和多帧语义融合可能占满两个核。让两者使用小核，
    # 给 SLAM 和控制留出大核。控制线程可用多个核，保留内核调度和抢占。
    split = (use_slam and semantic and LaunchConfiguration("vision_backend").perform(context) == "npu"
             and rk3576_affinity(context))
    def affinity(cores):
        return {"prefix": "/usr/bin/taskset -c " + cores} if split else {}

    snapshot = LaunchConfiguration("slam_snapshot").perform(context)
    overrides = {}
    if snapshot and not use_slam:
        raise ValueError("slam_snapshot 只允许用于 localization:=slam")
    if use_slam:
        if settings.get("base_frame", "base_link") != "base_link" or frame != "odom":
            raise ValueError("SLAM 需要原始轮式 odom 和 base_link")
        frame = "map"
        slam_path = LaunchConfiguration("slam_params_file").perform(context)
        with open(slam_path, encoding="utf-8") as stream:
            params = yaml.safe_load(stream)["slam_toolbox"]["ros__parameters"]
        for key, value in {"map_frame": frame, "odom_frame": "odom", "base_frame": "base_link",
                           "scan_topic": settings.get("scan_topic", "/scan"), "map_name": "/map",
                           "use_sim_time": True, "mode": "mapping"}.items():
            if params.get(key) != value:
                raise ValueError(f"SLAM 参数 {key} 应为 {value}")
        if params.get("map_file_name"):
            raise ValueError("请通过 slam_snapshot 加载经校验的位姿图")
        slam_params = [slam_path]
        if LaunchConfiguration("slam_dense_graph").perform(context) == "true":
            # 密集旧图重载时显式缩小局部搜索范围，保留闭环与独立的地图超时检查。
            slam_params.append({"link_scan_maximum_distance": 0.60,
                                "loop_search_maximum_distance": 0.45,
                                "map_update_interval": 2.3})
        if snapshot:
            folder = Path(snapshot).expanduser().resolve(strict=True)
            helper = Path(get_package_prefix("autonomous_exploration")) / "lib/autonomous_exploration/slam_snapshot.py"
            pose = json.loads(subprocess.check_output([str(helper), str(folder), "verify"], text=True))
            slam_params.append({"map_file_name": str(folder / "slam"), "map_start_pose": pose})
            overrides.update(loaded_snapshot=str(folder), recovery_directory=str(folder))
        actions.append(Node(package="slam_toolbox", executable="async_slam_toolbox_node",
                            name="slam_toolbox", output="screen", parameters=slam_params,
                            **affinity("4-7"),
                            additional_env={"OMP_NUM_THREADS": "1", "OPENBLAS_NUM_THREADS": "1",
                                            # 仅本地 Humble 加速库识别。慢仿真仍须成功匹配新激光。
                                            "AE_SLAM_SIM_HEARTBEAT": "1"}))

    if use_imu:
        # 只传递融合节点支持且在 YAML 中出现的参数，缺省项沿用 imu_odometry.py 的默认值。
        inputs = {key: settings[key] for key in
                  ("base_frame", "odom_topic", "imu_topic", "bridge_node", "use_sim_time")
                  if key in settings}
        # 每次启动产生独立的定位坐标系，避免上一趟的变换被新任务误用。
        local_frame = "exploration_imu_odom_" + uuid.uuid4().hex[:12]
        # wheel_frame 是原始轮式里程计的参考系，local_frame 是融合结果的参考系。
        inputs.update(wheel_frame=frame, local_frame=local_frame)
        # 融合节点用 IMU 航向和车轮位移估计位姿，发布到 /exploration/imu_odom。
        actions.append(Node(package="autonomous_exploration", executable="imu_odometry.py",
                            output="screen", parameters=[inputs]))
        # 下方的探索主节点和 RViz 共用这个坐标系，使规划与显示的位置一致。
        frame = local_frame

    # 三种定位方式都启动同一个 C++ 探索主节点。显式节点名对应 YAML 中的参数段。
    actions.append(Node(package="autonomous_exploration", executable="exploration_node",
                        name="autonomous_exploration", output="screen",
                        **affinity("3-6"),
                        # 关闭时为任务快照留出写盘时间。收到 SIGINT 后满 30 秒仍未退出才发送 SIGTERM。
                        sigterm_timeout="30",
                        # 先加载完整 YAML，再用本次选择的坐标系和功能开关覆盖其中的同名参数。
                        parameters=[path, {**overrides, "fixed_frame": frame, "use_imu_odometry": use_imu,
                                           "use_slam": use_slam,
                                           # 主节点据此启用与语义识别进程的任务通信。
                                           "room_semantics": semantic,
                                           # 开启后发布控制决策和对应的雷达特征，供 RobotScope 订阅录制。
                                           "record_decisions": LaunchConfiguration("record_decisions").perform(context) == "true",
                                           # 语义识别和视觉补查都开启时，探索任务才会安排补拍站点。
                                           "visual_survey": semantic and LaunchConfiguration("visual_survey").perform(context) == "true"}]))

    if semantic:
        # 语义地图节点汇总同一任务的多帧检测，发布物体列表和 RViz 标记。
        actions.append(Node(package="autonomous_exploration", executable="semantic_map.py", output="screen",
                            **affinity("0-3"),
                            # 限制该进程中 OpenBLAS 和 OpenMP 的线程数，减少与探索节点的 CPU 竞争。
                            additional_env={"OPENBLAS_NUM_THREADS": "1", "OMP_NUM_THREADS": "1"}))
        # 可执行脚本安装在包前缀的 lib/<包名> 下，模型与相机参数则由配置文件指定。
        executable = Path(get_package_prefix("autonomous_exploration")) / "lib/autonomous_exploration/semantic_camera.py"
        # 用选定的 Python 解释器运行相机脚本，以便加载该环境中的推理库。
        actions.append(ExecuteProcess(cmd=[
            LaunchConfiguration("vision_python"), str(executable),
            # 配置文件提供相机话题和检测阈值，profile 与 backend 选择模型配置和推理后端。
            "--config", LaunchConfiguration("semantic_config"),
            "--profile", LaunchConfiguration("vision_model"), "--backend", LaunchConfiguration("vision_backend"),
            # 视觉节点结合激光和机器人位姿定位物体，所以这里沿用探索节点的激光话题、基座坐标系和里程计。
            "--scan", settings.get("scan_topic", "/scan"), "--base", settings.get("base_frame", "base_link"),
            *(["--slam"] if use_slam else []),
            "--odom", "/exploration/imu_odom" if use_imu else settings.get("odom_topic", "/odom")],
            name="room_semantics", output="screen",  # 用此进程名在启动终端中显示相机日志。
            **affinity("0-3"),
            # 相机推理进程单独设置数值库线程上限，与语义地图进程的设置一致。
            additional_env={"OPENBLAS_NUM_THREADS": "1", "OMP_NUM_THREADS": "1"}))

    # rviz 参数为真时才启动 RViz。-d 加载项目的显示配置，-f 选择上面确定的固定坐标系。
    actions.append(Node(condition=IfCondition(LaunchConfiguration("rviz")), package="rviz2",
                        executable="rviz2", arguments=["-d", os.path.join(share, "rviz", "exploration.rviz"),
                                                       "-f", frame], output="screen",
                        # RViz 使用 /clock 的仿真时间显示带时间戳的传感器数据和 TF。
                        parameters=[{"use_sim_time": True}]))
    return actions


# ros2 launch 加载此文件时调用的入口。先声明命令行参数，再按解析后的取值创建节点。
def generate_launch_description():
    # 安装包的 share/autonomous_exploration 目录下包含 config 和 rviz 等资源。
    share = get_package_share_directory("autonomous_exploration")
    # 从 share 的上级目录逐层寻找最近的 .venv/bin/python，找不到时使用当前解释器。
    python = next((str(p / ".venv/bin/python") for p in Path(share).parents
                   if (p / ".venv/bin/python").is_file()), sys.executable)

    # DeclareLaunchArgument 定义默认值和可选值，运行时可用“参数名:=值”覆盖默认值。
    return LaunchDescription([
        # 探索算法与 ROS 接口共用的 YAML，例如地图分辨率、雷达话题和机器人基座坐标系。
        DeclareLaunchArgument("params_file", default_value=os.path.join(share, "config", "exploration.yaml")),
        # 是否打开 RViz。默认关闭，便于在无图形界面的板端启动。
        DeclareLaunchArgument("rviz", default_value="false"),
        # 室内语义识别总开关，控制语义地图和相机识别两个进程。
        DeclareLaunchArgument("semantics", default_value="true", choices=["true", "false"]),
        DeclareLaunchArgument("rk3576_affinity", default_value="auto", choices=["auto", "off"]),
        # RobotScope 决策采集开关。需要采集专家决策时设为 true。
        DeclareLaunchArgument("record_decisions", default_value="false", choices=["true", "false"]),
        # 是否在探索中安排视觉补查。此项在启用语义识别时生效。
        DeclareLaunchArgument("visual_survey", default_value="true", choices=["true", "false"]),
        # 选择语义配置文件中的室内检测配置 indoor 或通用目标检测配置 coco。
        DeclareLaunchArgument("vision_model", default_value="indoor", choices=["indoor", "coco"]),
        # 选择执行模型推理的硬件，默认使用板载 NPU，也可显式选择 CPU。
        DeclareLaunchArgument("vision_backend", default_value="npu", choices=["npu", "cpu"]),
        # 视觉解释器的默认值优先取环境变量 VISION_PYTHON，其次取上面找到的解释器。
        DeclareLaunchArgument("vision_python", default_value=os.environ.get("VISION_PYTHON", python)),
        # 相机输入、同步容差、检测阈值及各模型配置所在的 YAML 文件。
        DeclareLaunchArgument("semantic_config", default_value=os.path.join(share, "config", "semantics.yaml")),
        DeclareLaunchArgument("slam_params_file", default_value=os.path.join(share, "config", "slam_humble.yaml")),
        DeclareLaunchArgument("slam_dense_graph", default_value="false", choices=["true", "false"]),
        DeclareLaunchArgument("slam_snapshot", default_value=""),
        # imu 使用 IMU 航向与轮式位移融合定位，wheel 直接使用配置的轮式里程计。
        DeclareLaunchArgument("localization", default_value="slam", choices=["slam", "imu", "wheel"]),
        # Launch 执行到这里时调用 nodes(context, share)，展开本次选中的节点。
        OpaqueFunction(function=nodes, args=[share]),
    ])
