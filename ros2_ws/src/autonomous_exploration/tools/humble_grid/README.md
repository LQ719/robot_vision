# Humble 2.6.10 大图重建加速

这是可选的本地构建，只影响加载这份库的进程。普通 colcon 构建、原版 Toolbox 和 wheel、imu 的代码路径均可独立使用。

## 适用条件

在 RK3576 上，长时间静止、低速转向及多次恢复都可能使图顶点数超过四千。遇到扫描仍持续到达、/pose 间隔却随图更新增大的问题，应先核对时钟、外参、仿真实时因子和图规模。

[Humble 的 updateMap 和 addScan](https://github.com/SteveMacenski/slam_toolbox/blob/2.6.10/src/slam_toolbox_common.cpp) 使用同一把 smapper_mutex_。本工具从 [2.6.10 的原始源文件](https://github.com/SteveMacenski/slam_toolbox/tree/2.6.10/src) 构建 libtoolbox_common.so，唯一替换的调用在 SMapper::getOccupancyGrid。用全图外接矩形统一原点、分辨率、宽高，将同一版扫描序列分成四份。每份调用 Karto 原有的光束计数方法，将各格的整数通过数、命中数分别求和，再由 Karto 用原门限得出唯一的发布结果。临时计数数组在调用结束后释放，探索进程只使用订阅到的 /map。对少于 256 个顶点、超过 1,048,576 格的地图或线程资源不足的情况走原实现。

四个核同时工作可能增加峰值 CPU 和内存，目标是缩短持锁时间。对比时还要监测定位心跳、控制周期、温度及内存。此工具只核对指定版本的源文件及本机 Karto 头文件。升级 ROS 包或变更系统依赖后应使用干净终端重新构建、复测。

## 编译及回放

在已装完整 Humble 及 slam_toolbox 2.6.10 的 Jammy 机器上运行。仅编译本地库，不需要 sudo 安装到 ROS 目录。构建目录应当不存在。若需额外的头文件目录，可用 AE_EXTRA_INCLUDE 指定。

```bash
sudo apt install g++ binutils git libboost1.74-dev libtbb-dev libeigen3-dev
source /opt/ros/humble/setup.bash
source ~/ae-humble/install/local_setup.bash
cd ~/robot_vision/ros2_ws/src/autonomous_exploration
WORK=$(mktemp -d)
git clone --depth 1 --branch 2.6.10 https://github.com/SteveMacenski/slam_toolbox.git "$WORK/upstream"
bash tools/humble_grid/build.sh "$WORK/upstream/src" "$WORK/overlay"
source "$WORK/overlay/setup.bash"
ldd "$(ros2 pkg prefix slam_toolbox)/lib/slam_toolbox/async_slam_toolbox_node" | grep libtoolbox_common
AE_KARTO_VERIFY=1 python3 test/replay_slam.py "$WORK/replay" --rate 1
grep 'Karto verified' "$WORK/replay/mapper.log"
```

隔离回放需要仓库中的 Fortress 归档。验证时，每次大图重建都用同一组锁定的扫描运行新旧两条计算路径，检查宽、高、原点以及全部栅格字节。任何不一致立即报错。没有验证行时不能判为通过。该开关会额外执行完整的串行计算，严禁在行驶期间设置。

## 使用和回退

在探索终端先加载日常 ROS 环境，再加载经过验证的 overlay/setup.bash，正常用 localization:=slam 启动。先前的 launch 必须已退出。使用新终端，仅加载原 ROS 环境即可回退。安装路径不要移动，启动脚本会核对原版及优化库的摘要。不要在系统目录替换共享库。
