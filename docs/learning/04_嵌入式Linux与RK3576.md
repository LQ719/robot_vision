# 04　嵌入式Linux与RK3576

[手册目录](README.md)

## 学习目标

解释板端部署、数据搬运、Linux 调度与延迟测量。

## 前置知识

基础 Linux、线程、数组、字节与位。

## 基础概念

同一板上进程虚拟内存分离，CPU 调度与 NPU 执行经过不同队列。

## 数学原理

平均在途数量 $N=\lambda W$ 适用于稳定系统。控制期限看尾部延迟 $P_{99}$ 与最坏观测值。

## 项目实际源码分析

### 板卡选择和数据的代价

鲁班猫 3 的 RK3576 包含四核 Cortex-A72、四核 Cortex-A53 和 NPU。厂商给出 6 TOPS 规格。实际模型帧率依赖算子、量化、带宽和输入调度。项目能证实的选型理由是这块板已可用、能运行 Humble、部署 RKNN 和直接测端侧资源。没有与其他 SoC 同条件的功耗、成本或延迟对比。归档记录 Ubuntu 22.04.5、内核 6.1.99-rk3576、Lite2 2.3.2、Runtime 2.1.0、驱动 0.9.8，属于那次实验环境。[野火板卡手册](https://doc.embedfire.com/linux/rk3576/quick_start/zh/latest/doc/lubancat/lubancat3.html)、[field-validation.md L22](../../validation/patrol/mission/field-validation.md#L22)。

以本项目 640×480 RGB8 为例，一帧 $640·480·3=921600$ B。假设 10 Hz，裸负载约 9.216 MB/s 或 73.73 Mbit/s，尚不含 DDS 分片与网络头。`pixels` 通过只读视图处理 stride。`letterbox` 分配/缩放目标画布，ONNX 分支转 NCHW 浮点，板端给 RKNNLite 喂 NHWC uint8。程序没有保证从 DDS 网卡到 NPU 的端到端零拷贝。JPEG 节省传输量，却增加 CPU 编解码、损失和时延。[pixels · rosio.py L28](../../vision/rosio.py#L28)、[letterbox · detector.py L12](../../vision/detector.py#L12)、[Detector.detect · detector.py L164](../../vision/detector.py#L164)、[Relay.consume · live.py L153](../../vision/live.py#L153)。

DDS 中间件负责发现、序列化和网络传输。业务函数接收已构造的 ROS 消息。`pixels` 根据 `height/width/step/is_bigendian` 恢复布局。Socket 是 OS 的通信端点，此主链没有手写 socket 协议。补充练习可用本机 UDP 传带序号、时间戳和长度的模拟小包，统计乱序和丢失。JSON 适合稀疏结果，逐像素转 JSON 会极大增加开销。[rgb_image · rosio.py L41](../../vision/rosio.py#L41)、[DetectionService.consume · live.py L52](../../vision/live.py#L52)、[active-graph.json L1](../../validation/patrol/active-graph.json#L1)。

### Linux 进程、调度与部署

进程隔离地址空间，线程共享堆和文件描述符。RSS 含共享页并受分配器影响，一段上升曲线不足以证明泄漏。普通 Linux 调度下 DDS 接收、Python 和 C++ 控制可能竞争 CPU 与内存带宽，缺页、分配、磁盘写入和动态调频都影响最慢帧。`os.nice(5)` 降低统计进程竞争权重，launch 约束推理/统计的 BLAS 和 OpenMP 线程。20 Hz 定时器的目标周期为 50 ms，代码没有最坏响应时间证明。硬实时需建立截止期限、最坏执行与阻塞时间预算，配合独立底层控制器验证。[main · semantic_map.py L104](../../ros2_ws/src/autonomous_exploration/scripts/semantic_map.py#L104)、[nodes · exploration.launch.py L16](../../ros2_ws/src/autonomous_exploration/launch/exploration.launch.py#L16)、[ExplorationNode::controlTick · ros_control.cpp L122](../../ros2_ws/src/autonomous_exploration/src/ros_control.cpp#L122)。

此仓的板端路线是在 ARM64 上用 colcon 原生编译，Python 安装器按角色和架构装环境。若研究交叉编译，x86 主机需 AArch64 工具链、与板相配的 sysroot 和 ROS 依赖。产物用 `file`、`readelf -h`、依赖/ABI 对照与板端离线冒烟验收。x86 虚拟环境不能整体复制当 ARM64 运行时。部署还须核对模型、解码器摘要和 Python 搜索路径。[install L1](../../scripts/install#L1)、[find_package(ament_cmake REQUIRED) · CMakeLists.txt L8](../../ros2_ws/src/autonomous_exploration/CMakeLists.txt#L8)、[install · patrol_model.py L33](../../vision/patrol_model.py#L33)。

### 可直接使用的只读观测

| 命令 | 观察值与解释 |
|---|---|
| `uname -m`、`lscpu`、`cat /etc/os-release` | 核实用户空间、CPU 核心及系统版本，再解释板端二进制兼容性。 |
| `ps -eLo pid,tid,psr,pcpu,stat,comm --sort=-pcpu \| head -30` | 区分忙线程、被阻塞线程和进程总开销，psr 是最近运行核心。 |
| `top -H -p <PID>`、`cat /proc/<PID>/status`、`cat /proc/<PID>/smaps_rollup` | 观测多线程负载、VmRSS 与 PSS，多次间隔采样。 |
| `free -h`、`vmstat 1 5`、`df -h .` | 区分缓存、换页、I/O 等待和日志磁盘空间。 |
| `ip -br addr`、`ip -s link`、`ss -uapn` | 核实两机可达的网卡，比较计数器增量。单端看到 UDP socket 还不能证明 DDS 匹配。 |
| `file ros2_ws/build/autonomous_exploration/exploration_node`、`ldd ros2_ws/build/autonomous_exploration/exploration_node` | 检查 ELF 架构和共享库定位。 |
| `cat /sys/kernel/debug/rknpu/load` | 驱动挂载且有读取权限时代表采样时刻利用率。不可读时记录缺测。不能据此填 0。 |
| `journalctl -k -b \| tail -60` | 权限允许时查设备复位、内存不足或驱动错误，再对齐进程日志。 |

使用同一输入固定预热、线程数与采样窗口，记录源码和模型 SHA、采样数、P50/P95/P99、丢帧和墙钟吞吐。异常退出后应检查新的任务 ID、最后成功写入的快照及保护输出，断电丢失内存状态与普通进程退出是两种条件。[SystemStats.sample · patrol_log.py L55](../../vision/patrol_log.py#L55)、[percentiles · semantic_report.py L74](../../vision/semantic_report.py#L74)、[ExplorationNode::saveFinalSnapshot · ros_control.cpp L491](../../ros2_ws/src/autonomous_exploration/src/ros_control.cpp#L491)。

## 设计原因

将卷积放在专用硬件，保留 CPU 上分支密集的导航、几何和后处理。

## 算法优缺点

板端功耗和资源可测，动态调频、网络和调度抖动限制时限保证。

## 常见故障

CPU 忙、NPU 空闲，或日志把模型调用时长当端到端延迟。

## 调试与验证方法

同时采集进程、线程、消息龄期、模型调用和实际输出速率。

## 独立实践任务

用离线帧分别估算原图传输量和预处理临时内存。

## 知识掌握检查清单

- [ ] 能区分 RSS、系统缓存与张量内存
- [ ] 能解释普通 Linux 的期限边界

## 推荐参考资料

[鲁班猫 3 硬件手册](https://doc.embedfire.com/linux/rk3576/quick_start/zh/latest/doc/lubancat/lubancat3.html)、[field-validation.md L22](../../validation/patrol/mission/field-validation.md#L22)、[Linux 内核调度文档](https://docs.kernel.org/scheduler/index.html)。
