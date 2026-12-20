# Humble 2.6.10 大图重建加速

这是可选的本地构建，只影响加载这份库的进程。普通 colcon 构建、原版 Toolbox 和 wheel、imu 的代码路径均可独立使用。

## 适用条件

在 RK3576 上，长时间静止、低速转向及多次恢复都可能使图顶点数超过四千。遇到扫描仍持续到达、/pose 间隔却随图更新增大的问题，应先核对时钟、外参、仿真实时因子和图规模。

[Humble 的 updateMap 和 addScan](https://github.com/SteveMacenski/slam_toolbox/blob/2.6.10/src/slam_toolbox_common.cpp) 使用同一把 smapper_mutex_。本工具从 [2.6.10 的原始源文件](https://github.com/SteveMacenski/slam_toolbox/tree/2.6.10/src) 构建 libtoolbox_common.so，在 SMapper::getOccupancyGrid 中用全图外接矩形统一原点、分辨率、宽高，将同一版扫描序列分成四份。每份保留 Karto 原有的量程和命中判断。同一起点格的连续射线按终点格计数，使用 Karto 的 TraceLine 走一次相同路径，按重复次数累加通过数。命中射线逐条增加端点的通过数和命中数。越界终点交给原算法处理。起点变化或分片结束就结算。四份整数计数相加后，Karto 按原门限计算最终地图。临时计数数组在调用结束后释放，探索进程只使用订阅到的 /map。对少于 256 个顶点、超过 1,048,576 格的地图或线程资源不足的情况走原实现。

四个核同时工作可能增加峰值 CPU 和内存，目标是缩短持锁时间。对比时还要监测定位心跳、控制周期、温度及内存。此工具只核对指定版本的源文件及本机 Karto 头文件。升级 ROS 包或变更系统依赖后应使用干净终端重新构建、复测。

## 慢仿真下的匹配

本项目的 launch 仅对 SLAM Toolbox 子进程设置 `AE_SLAM_SIM_HEARTBEAT=1`。构建时，`sim_heartbeat.patch` 在临时副本中修改扫描限频条件。使用仿真时钟时，若距上次选帧已过 700 ms 且本次激光的时间戳严格前进，可在原有 0.5 s 仿真时间间隔到达前处理新扫描。暂停、跳帧、运动条件、坐标变换和匹配质量检查仍生效。不会重复发布旧位姿。慢仿真下每仿真秒可能保存更多扫描，需关注图规模。未设置该变量的进程仍按原间隔选帧。

回环计算或密集扫描可能让新到达的位姿对应很早的采样时间。启用该选项并设置 `scan_queue_size: 1` 时，建图节点的 DDS 订阅和 TF 过滤器各保留一帧。首帧初始化后，若候选扫描在仿真时钟中的年龄超过 `transform_timeout`（项目默认 0.46 秒），在匹配前跳过，保持上次有效匹配的时间戳。该策略只影响建图。控制器独立接收激光，仍校验扫描、里程计、匹配时间戳和定位协方差。

## 编译及回放

在已装完整 Humble 及 slam_toolbox 2.6.10 的 Jammy 机器上运行。仅编译本地库，不需要 sudo 安装到 ROS 目录。构建目录应当不存在。若需额外的头文件目录，可用 AE_EXTRA_INCLUDE 指定。

```bash
sudo apt install g++ binutils git patch libboost1.74-dev libtbb-dev libeigen3-dev
source /opt/ros/humble/setup.bash
source ~/ae-humble/install/local_setup.bash
cd ~/robot_vision/ros2_ws/src/autonomous_exploration
WORK=$(mktemp -d)
git clone --depth 1 --branch 2.6.10 https://github.com/SteveMacenski/slam_toolbox.git "$WORK/upstream"
bash tools/humble_grid/build.sh "$WORK/upstream/src" "$WORK/overlay"
source "$WORK/overlay/setup.bash"
ldd "$(ros2 pkg prefix slam_toolbox)/lib/slam_toolbox/async_slam_toolbox_node" | grep libtoolbox_common
python3 test/check_slow_slam.py "$(ros2 pkg prefix autonomous_exploration)/lib/autonomous_exploration/exploration_node" "$PWD/config/exploration.yaml"
AE_KARTO_VERIFY=1 python3 test/replay_slam.py "$WORK/replay" --rate 1
grep 'Karto verified' "$WORK/replay/mapper.log"
```

隔离回放需要仓库中的 Fortress 归档。验证时，每次大图重建都用同一组锁定的扫描运行新旧两条计算路径，检查宽、高、原点、每格通过和命中次数以及全部栅格字节。任何不一致立即报错。没有验证行时不能判为通过。该开关会额外执行完整的串行计算，严禁在行驶期间设置。

## 使用和回退

在探索终端先加载日常 ROS 环境，再加载经过验证的 overlay/setup.bash，正常用 localization:=slam 启动。先前的 launch 必须已退出。使用新终端，仅加载原 ROS 环境即可回退。安装路径不要移动，启动脚本会核对原版及优化库的摘要。不要在系统目录替换共享库。
