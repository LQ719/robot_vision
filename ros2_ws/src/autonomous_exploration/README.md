# 移动机器人动态节点 DFS 自主探索

在 ROS 2 Humble 中运行的 C++17 功能包。机器人可用 SLAM Toolbox 异步建图，也能使用 IMU 或轮式里程计栅格。探索器从开口生成拓扑边，优先探索当前节点的顺时针分支。走到遮挡后再观察，实际到达父节点后弹栈。局部 DFS 返回根节点后检查全图前沿，补查到达后从新视点继续 DFS。默认返航到启动时记录的位置和朝向。首个观察节点 N0 单独保存，可用 YAML 选择为返航目标。

[算法、状态与参数](docs/algorithm.md) · [原工程接口、部署和故障诊断](docs/interfaces.md) · [实验记录与已知限制](docs/experiments.md) · [历史 N5 回溯记录](docs/failure-analysis-20261204.md) · [最新 N16 故障、复测命令与实验对比](docs/dfs-validation.md)

## SLAM Toolbox 入口

[Humble 双机部署、TF、调参、快照与验证](docs/slam.md)。完成依赖安装并加载工作区后执行下列命令。省略定位参数时使用 `slam`，默认同时启动视觉。下面的检查关闭视觉以单独测试 SLAM。

```bash
ros2 launch autonomous_exploration exploration.launch.py localization:=slam semantics:=false
# 另一同域终端，确认 SLAM 地图就绪、状态为 IDLE 且 input_ready 为 true
ros2 topic echo /exploration/status --field data --once
# 确认安全后单独执行
ros2 service call /exploration/start std_srvs/srv/Trigger '{}'
```

SLAM 模式仅使用 Toolbox 的 /map，保存 slam.posegraph 和 slam.data。下文的 map_odds.bin、首帧定中心及按射线扩展地图适用于 imu 和 wheel。SLAM 下重新 start 保留正在运行的位姿图，新建空图需要重新启动 launch。

## 在鲁班猫上编译与测试

默认 launch 同时启动 RK3576 视觉推理，探索后会在实测可达的观察点转向补拍。图像和 JSON 与导航快照保存在同一运行目录。[语义建图部署、测试与结果说明](docs/room-semantics.md)

当前工作区为 `/home/cat/robot_vision/ros2_ws`。新机器使用 Ubuntu 22.04 ARM64 或 amd64、ROS 2 Humble、系统 Python 3、C++17 编译器、colcon 和 rosdep。完成 ROS 环境安装后，在工作区执行以下命令。已有依赖的板端可以直接构建。

```bash
cd ~/robot_vision/ros2_ws
source /opt/ros/humble/setup.bash
rosdep install --from-paths src --ignore-src -r -y
MAKEFLAGS="-j2 -l2" colcon build --packages-select autonomous_exploration \
  --cmake-args -DCMAKE_BUILD_TYPE=Release -DBUILD_TESTING=ON
source install/setup.bash
colcon test --packages-select autonomous_exploration --event-handlers console_direct+
colcon test-result --verbose
```

核心算法依赖 STL、yaml-cpp。ROS 外壳使用 rclcpp、TF2、urdf 和标准消息。RK3576 已原生编译，无需 NPU。内存紧张时可在构建命令前用 `taskset -c 0,1` 限制并行构建使用的 CPU。部署到另一块板时复制源码到目标工作区重新构建，PC 端运行原 Fortress 世界与桥即可。

## 在原仿真中运行

当前联调使用 DDS 域 20。在仿真电脑 WSL 中加载原工作区并启动仿真总入口。已经有仿真运行时直接保留当前进程。

```bash
cd ~/rk3576_robot/simulation_ws
source /opt/ros/humble/setup.bash
source install/setup.bash
export ROS_DOMAIN_ID=20
ros2 launch robot_bringup simulation.launch.py
```

该入口启动 Gazebo Fortress、机器人、`/sim_bridge`、`/control_guard`、`robot_state_publisher` 和 RViz2。在鲁班猫上的另一个终端加载板端工作区并启动探索节点。

```bash
cd ~/robot_vision/ros2_ws
source /opt/ros/humble/setup.bash
source install/setup.bash
export ROS_DOMAIN_ID=20
ros2 topic info /scan -v
ros2 topic info /cmd_vel -v
ros2 launch autonomous_exploration exploration.launch.py
```

默认只建图、显示状态，显式调用启动服务后才接管仿真底盘。先确认域内只有一个 `/autonomous_exploration` 节点，再启动新进程。带桌面的同机启动可加 `rviz:=true`。默认启动异步 SLAM Toolbox，使用 map 坐标系。需要 IMU 航向校正的对照组时显式指定 `localization:=imu`。仿真电脑单独运行 RViz 时，加载包内 `rviz/exploration.rviz`，将 Fixed Frame 设为 `ros2 param get /autonomous_exploration fixed_frame` 返回的名称。对照实验可加 `localization:=wheel` 使用原始轮式里程计。已有手动驾驶程序结束发布速度后即可开始新任务。在另一个加载同一工作区并设置同一域的终端执行所需服务。

```bash
ros2 service call /exploration/start  std_srvs/srv/Trigger '{}'
ros2 topic echo /exploration/status --field data
ros2 service call /exploration/pause  std_srvs/srv/Trigger '{}'
ros2 service call /exploration/resume std_srvs/srv/Trigger '{}'
ros2 service call /exploration/save   std_srvs/srv/Trigger '{}'
ros2 service call /exploration/stop   std_srvs/srv/Trigger '{}'
```

`save` 在响应中返回绝对目录。默认保存在启动目录的 `exploration_runs/` 下，包含三值地图、定位源对应的数据（SLAM 位姿图或 IMU 和 wheel 的 `map_odds.bin`）、拓扑及 DFS 栈、轨迹、规划事件、故障扫描 `scan.csv` 和算法参数。`sensor_diagnostics.yaml` 是保存时最新的里程计与 IMU，时间戳可能与故障扫描不同。COMPLETED、ERROR、INCOMPLETE 都会停车并自动保存。成功目录以 `completed-` 开头，其他终态以 `failure-` 开头，原子提交后可见。每次保存另有 `metrics.csv` 和分模式的 `trajectory_modes.csv`。下一次调用 `start` 会建立新任务。IMU 和 wheel 同时建立新地图。SLAM 模式复用当前 Toolbox 图，重新建空图请重启 launch。

### 查看每次探索的轨迹图

任务结束、调用 `/exploration/stop` 或在运行探索节点的终端按一次 **Ctrl+C** 后，节点会在本次结果目录生成 `trajectory-map.png` 并打印绝对路径。手动停止的任务标记为 `INCOMPLETE`。`/exploration/save` 也可以在途中导出当前地图和轨迹。图题给出实际终态和里程。蓝色为局部探索，橙色为回溯，紫色为前沿补查，青绿色为返航。圆圈和叉号分别标记起点和最后位置，坐标刻度单位为米。老快照只有里程计坐标时使用单色轨迹。

按上面的命令从工作区启动时，可在鲁班猫的 VS Code 终端打开最近生成的图，或打印其归档位置。

```bash
cd ~/robot_vision/ros2_ws
code -r exploration_runs/latest-trajectory.png
readlink -f exploration_runs/latest-trajectory.png
```

探索成功后，轨迹图和房间探索与物体统计图都会自动标注完成时间（北京时间，精确到秒）。原始报告时间取自 `completed-<Unix 纳秒>-<进程号>` 目录中的完成快照时间，离线复核报告通过 `review_of` 沿用原任务时间，与仿真耗时分开显示。复制归档后保留原目录名，重新出图也会沿用原完成时间。手动快照和未完成的任务不标注完成时间。

每次结果都有独立的 PNG。已有地图和 `trajectory.csv` 的旧结果目录支持单独补图。

```bash
ros2 run autonomous_exploration render_trajectory.py /旧任务结果目录的绝对路径
```

如需继续原来的回溯或返航，可在机器人保持故障现场、传感器和保护链均有效时，显式指定完整快照：

```bash
# IMU / wheel 旧流程。SLAM 先用 slam_snapshot 重启，见 docs/slam.md
ros2 param set /autonomous_exploration recovery_directory /故障快照的绝对路径
ros2 service call /exploration/recover std_srvs/srv/Trigger '{}'
```

恢复成功后保持停车，显式调用 `/exploration/start` 才继续运动。恢复会核对坐标系、外形与安全参数、原始栅格证据、拓扑栈、现场位姿和激光特征，然后重新规划；只有真实到达父节点才弹栈。如果当前地图不能提供安全路线，仍会停车并报告 ERROR。`resume` 是恢复暂停或紧停，`recover` 用于符合条件的回溯或返航故障快照。

## 配置和调试

从 `config/exploration.yaml` 复制一份实验配置，再使用 `params_file:=/绝对路径/实验.yaml` 启动。ROS 话题可通过参数或 remapping 指定。节点在启动时验证速度、加速度、证据权重、范围、地图大小及门限组合。碰撞模型和雷达外参在运行时读取。地图从 `map_cells` 按观测需要扩展至 `map_max_cells`；超过上限的观测会置位 `map_clipped` 并使任务不能报告完整成功。恢复旧快照时历史裁剪标记会保留，`last_scan_clipped` 只描述最新扫描。

```bash
ros2 run tf2_ros tf2_echo base_link laser_link
ros2 topic hz /scan
ros2 topic hz /odom
ros2 param get /sim_bridge config_file
ros2 param get /control_guard timeout_ms
ros2 topic echo --once /exploration/status --field data
```

独立复测可在源码目录运行 `python3 test/record_sim.py 任务.jsonl`，记录状态、里程计速度与请求/受保护速度。测试程序只订阅相关话题。几何场景闭环和 ROS 安全测试的重放指令及指标定义见实验记录。

