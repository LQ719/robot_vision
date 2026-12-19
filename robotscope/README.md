# RobotScope V3.1 · 工作区候选版

**机器人全链路性能分析、实时性检测与故障诊断**

在一台 Linux 设备上启动采集，就能在浏览器查看系统负载、进程线程、I/O、网卡和硬件。多台 Agent 连接到同一个 Server 时共享一次运行会话。关闭机器人后仍可查原始样本、事件和故障窗口。默认仅绑定 IPv4 回环地址。核心采集和 TCP 收发使用 C++17，历史、只读 HTTP 服务与可选 ROS 2 观察器使用 Python。

从“性能分析 → 全链路时延分析”进入八个分析页签。可直接点击异常点，查看该帧的排队、推理、发布和回调，再跳到故障窗口或实验对比。五组导航保留 19 个旧视图的书签。旧库仍可回放，缺少逐帧记录时显示“暂无有效样本”。

[操作与预算配置](docs/latency_profiler.md) · [部署、迁移与回滚](docs/v3_architecture.md) · [链路与 API](docs/trace_protocol.md) · [时钟可信度](docs/clock_sync.md) · [实验方法](docs/latency_benchmark.md) · [运行开销](docs/performance_optimization.md) · [验收报告](docs/v3_acceptance_report.md)

## 分布式低开销运行

推荐把接收、SQLite、分析和 Dashboard 放在 PC。板端运行 Remote Lite，按需加 ROS 观察器，录制和预览在 PC 独立加入 DDS。默认使用 SSH 反向转发，旧 Local 仍可用。主工程中原有的 trace record 是另一套同机启动方式，选择其一即可。

**[从两端未启动开始逐条操作](docs/delivery_report.md#修改完成后我应该怎么操作)** · [首次部署及参数](docs/deployment_guide.md) · [每日操作](docs/user_guide.md) · [排障](docs/troubleshooting.md) · [迁移与回滚](docs/migration_guide.md)

[迁移前后架构和线程](docs/distributed_architecture.md) · [A–G 对照方法](docs/benchmark_guide.md) · [实测与局限](docs/performance_optimization.md) · [变更清单与交付报告](docs/delivery_report.md)

两端完成 Release 构建后，可从各自工程根目录运行。PC 启动 Server 后，按[部署指南](docs/deployment_guide.md#3-首选-ssh)建立 SSH 隧道，再运行板端命令。PC 和板端分别在各自终端导出 ROBOTSCOPE_BIN。使用 ROS 的板端先加载与业务相同的域和 RMW。

```bash
# PC
export ROBOTSCOPE_BIN="$PWD/robotscope/build-edge"
robotscope/scripts/run start server --server-config robotscope/config/server.json --db "$PWD/robotscope/data/edge.sqlite" --preview-root "$PWD/robotscope/data/preview"
```

```bash
# 板端
source /opt/ros/humble/setup.bash
export ROBOTSCOPE_BIN="$PWD/robotscope/build-edge"
export ROS_DOMAIN_ID=20 ROS_LOCALHOST_ONLY=0 RMW_IMPLEMENTATION=rmw_fastrtps_cpp
export ROBOTSCOPE_TRACE="rs-$(id -u)-exploration-$ROS_DOMAIN_ID"
robotscope/scripts/run check --port 19411
robotscope/scripts/run start remote --device rk3576 --profile lite --ros --npu --port 19411
robotscope/scripts/run status remote
```

浏览器打开 [全链路时延](http://127.0.0.1:9410/#latency)。逐帧业务须在启动前设置相同的 ROBOTSCOPE_TRACE。板上 `robotscope/scripts/run stop remote`，再停隧道和 PC 的 `robotscope/scripts/run stop server`。旧测试和旧部署示例见下文。

## V3.1 数据准确性

[低开销采集、异常前后追踪与板上测试](docs/monitor_overhead.md)

[修复与验收报告](docs/DATA_ACCURACY_REMEDIATION.md) · [指标字典](docs/v3.1/metrics_dictionary.md) · [运行手册](docs/v3.1/runbook.md) · [未验证项目](docs/v3.1/pending.tsv) · [变更记录](../CHANGELOG.md)

本机已核对 RK3576 双核忙碌比例。未获授权时，频率可用而分核负载不可用。五份旧库中的 20,156 个历史 NPU 调频读数只作诊断留存。查看占用请打开「ROS 2 与通信 → ROS 2 与机器人 → NPU / GPU」。时延趋势使用同一实例的单调时间，全局回放游标仍按接收时间定位。

本轮尚未更新线上页面。在本机工作区可直接双击 `robotscope/build-showcase-v31/index.html` 打开新回放，`legacy/index.html` 保留旧案例。也可在项目根目录运行以下命令，终端会打印本次服务的地址。

```bash
robotscope/scripts/run history --port 0 --db robotscope/data/v3.1-private/vision.sqlite --lab-root robotscope/docs/evidence/lab
```

新片段是固定图像本机推理，包含 11 个遥测样本和 58 个视觉根阶段。第 51 帧有 77.36 ms 尚未被直接子阶段覆盖，不能据此确定根因。独立任务的地图和其他实验使用各自的证据。

![当前回放中的分核负载](docs/v3.1/public/npu.png)

## 回放一组已测链路

[浏览器直接体验 RK3576 实测回放](https://lq719.github.io/robot_vision/#network) · [查看时延趋势与逐帧追踪](https://lq719.github.io/robot_vision/#latency) · [下载离线版与构建说明](showcase/README.md)

以下命令适用于本次验收所在工作区。数据库在本机忽略目录中，其他机器可按[实验步骤](docs/latency_benchmark.md)重新采集。历史服务只读，默认使用本机 9410 端口。

```bash
robotscope/scripts/run history --db robotscope/data/v3-acceptance-20261213/vision.sqlite --lab-root robotscope/docs/evidence/lab
```

打开[全链路时延分析](http://127.0.0.1:9410/#latency)。归档为 RK3576 上使用固定输入进行的真实 NPU 推理。另有 `vision-long.sqlite` 和隔离域安全测试的 `motion.sqlite`。查看控制页时切换到后者。实时采集默认关闭逐帧探针，须在同机 Agent 和业务进程启动前设置相同的 `ROBOTSCOPE_TRACE`。浏览器只展示已经收到的测量。

![旧片段的逐帧统计，使用 V3.1 界面](docs/v3.1/legacy/latency.png)

## 打开一次真实任务

实时模式下，「导航与控制 → 自主探索」默认自动跟随最新任务。选定具体归档可固定查看历史结果。若探索运行在鲁班猫、网页服务运行在电脑，请在电脑上[开启任务图同步](docs/user_guide.md#让导航页在任务结束后自动换图)，让新生成的统计图和轨迹自动出现在网页中。

已有 field.sqlite 时可直接打开历史视图。此命令自动分配空闲 HTTP 端口，终端会打印地址。在“自主探索”从顶部选择任务归档。若任务保存了 `room-summary.png`，页面会直接展示《房间探索与物体统计》原图，点击可看原尺寸。图下方的交互地图可缩放和切换阶段。在“视觉与语义感知”可检查同帧照片和逐帧检测。

```bash
robotscope/scripts/run history --db robotscope/data/field.sqlite --port 0 \
  --mission-root ros2_ws/exploration_runs
```

![房间探索与物体统计。该任务行驶 118.73 米，定位到 5 类共 11 个物体。](../ros2_ws/exploration_runs/completed-1796965368311312355-2418/room-summary.png)

采集目标是当前任务时，先在设备的实际 DDS 环境启动观察器。可用的扫描、IMU、里程计、视觉结果和探索状态会写入本地快照。附加选项 `--business-topics` 开启计划、目标、关节和控制消息观测。`--camera-topic /camera/image_raw` 显式订阅指定相机并测量到达率和源戳节奏，原始图像会增加 DDS 带宽。可按实际话题名更换，也可以仅使用推理节点已记录的输入频率。

```bash
source /opt/ros/humble/setup.bash
observer_dir="${XDG_RUNTIME_DIR:-/tmp}/robotscope-$(id -u)"
robotscope/scripts/run ros --business-topics --output "$observer_dir/ros.json"
```

在另一终端从仓库根目录开启一次新运行。已运行的采集可以直接打开它打印的地址。独立实时会话需要自己的数据库与空闲遥测端口，`--port 0` 只分配 HTTP 端口。

```bash
export ROBOTSCOPE_BIN="$PWD/robotscope/build-v2"
observer_dir="${XDG_RUNTIME_DIR:-/tmp}/robotscope-$(id -u)"
robotscope/scripts/run local --device rk3576 --port 0 --telemetry-port 19411 \
  --db robotscope/data/business.sqlite --ros-file "$observer_dir/ros.json" \
  --mission-root ros2_ws/exploration_runs --preview-root "$observer_dir/preview"
```

二进制按下文编译到 `robotscope/build` 时使用对应目录。地图转换、离线报告与图像预览还使用系统的 PyYAML 和 Pillow。观察器与 Agent 共用单调时钟和本地快照路径。预览、跨机连接、导入和报告导出示例见操作说明。[V2.1 使用与验证](../docs/learning/RobotScope/20_V2.1全仓迁移与验收.md)

| 阶段 | 已实现和验证 | 尚待验证或规划 |
|---|---|---|
| P0 独立监控 | Linux 采集、有界队列、SQLite 会话、SSE 监控及离线回放均已在 RK3576 运行 | 24 小时以上资源曲线和真实掉电恢复待测 |
| P1 业务集成 | 板内双 Agent、真实 DDS 端点、RKNN 结果、RK devfreq、探索状态与仿真安全回归 | PC/WSL 与板端的物理链路、真实底盘反馈待测 |
| P2 故障与诊断 | 完整前后窗口、重连与配额故障、GDB core、strace、回环 iperf3、NPU 开关对照 | 现场 perf、特权抓包和厂商逐核数据依赖匹配工具和权限 |
| P3 工程交付 | 启动与导出脚本、自动回归、浏览器测试；关键导航记录另有有界落盘、补传与确认 | 跨设备物理断网及断电恢复待验证 |

## 传感器录制、回放与导航训练

RK3576 同机隔离对照中，监控档的板端采集进程占用单核 1.46%，导航档含关键数据补传为 12.58%。导航两轮导出 477 / 528 条有效决策样本。[四档性能与验证边界](../docs/learning/RobotScope/数据采集与训练/06_板端验收.md)

电脑可独立录制完整 LaserScan、里程计、IMU、关节、TF、模型、导航目标/状态和可选控制决策。full 模式增加相机、视觉结果、地图、轨迹和拓扑。每个 Session 会列出实际收到的话题、数量和缺失项。系统遥测沿用原 Agent。原始录制默认 SQLite3，可通过配置映射真实传感器。

```bash
source /opt/ros/humble/setup.bash
robotscope/scripts/run collection record --robot r01 --session run01 --mode navigation --scene office --batch day01
# 停止录制后执行
S="$PWD/robotscope/data/sessions/r01/run01"
robotscope/scripts/run collection verify "$S"
robotscope/scripts/run collection dataset "$S" --out "$PWD/robotscope/data/datasets/nav01"
```

严格导航训练需要在现有探索启动参数中启用 `record_decisions:=true`。每条有效样本包括 360 维雷达、相对目标距离/角度、实际线/角速度，以及 2 维专家请求速度。未接入的保护反馈或碰撞真值会标注未知。电脑与板端使用各自的时钟字段；现场保留控制、保护与已有 DDS 配置。中文专题包含双机启动、可选板端缓存、故障定位、Dashboard 录制/回放和实测验收步骤。[审计](../docs/learning/RobotScope/数据采集与训练/01_审计与实施.md) · [操作手册](../docs/learning/RobotScope/数据采集与训练/02_分布式录制与会话.md) · [数据契约](../docs/learning/RobotScope/数据采集与训练/03_决策与训练数据契约.md) · [补传与故障](../docs/learning/RobotScope/数据采集与训练/04_背压补传与故障黑匣子.md) · [回放与性能](../docs/learning/RobotScope/数据采集与训练/05_隔离回放与性能实验.md)

## 本地启动

从仓库根目录执行。Ubuntu 22.04 的编译依赖如下，SQLite 由系统 Python 的 sqlite3 模块提供。可选 ROS 适配器还使用 Humble 消息包及 python3-yaml。

```bash
sudo apt install build-essential cmake nlohmann-json3-dev zlib1g-dev python3 python3-yaml python3-pil
cmake -S robotscope -B robotscope/build -DCMAKE_BUILD_TYPE=Release
cmake --build robotscope/build -j2
robotscope/scripts/run local
```

打开 [本机 Dashboard](http://127.0.0.1:9410)。默认配置每秒采集一次 Agent 自身，并每十个周期按实际进程名或可执行文件名查找 exploration_node。可以通过 `--pid` 增加 Python 节点或其他进程，或以 `--config` 指定一份配置。Ctrl+C 先结束 Agent，再给 Server 刷新时间。运行数据在 `robotscope/data/`，目录已加入 Git 忽略规则。[采集配置](config/agent.json) · [启动入口](scripts/run)

```bash
robotscope/scripts/run local --device board --db robotscope/data/field.sqlite
# 关闭上述服务后，在同一台设备或复制好的归档上回放
robotscope/scripts/run history --db robotscope/data/field.sqlite
robotscope/scripts/run export --db robotscope/data/field.sqlite --format report
robotscope/scripts/run export --db robotscope/data/field.sqlite --format csv --output history.csv
robotscope/scripts/run export --db robotscope/data/field.sqlite --format json --output history.json
```

Dashboard 默认使用 9410，实时接收器默认使用 9411。若已有服务占用 Dashboard 端口，可在 `run local` 或 `run history` 命令后加 `--port 0`，打开终端打印的地址。也可用 `--port 9413` 指定一个空闲端口。同时运行两个实时服务时，第二个还需要独立的遥测端口，例如 `--telemetry-port 9414`。可用 `ss -ltnp` 查看监听进程。

历史页面可选会话、设备实例和接收时间范围。拖动时间轴可从整个会话定位，蓝色条带表示已加载的明细。上个 / 下个样本逐条检查，“播放”按记录间隔推进，可选 0.5×、1×、2×、5× 和 10×。点击事件详情可在触发时刻查看资源。故障工作台保留翻页前的证据，分别给出已保存记录和采样的覆盖时长。命令行 JSON、CSV 和 report 导出支持 `--session`、`--device`、`--instance`、`--pid`、`--from-ms` 和 `--to-ms`。

## 旧版可选拓扑，板端 SSH 连接 PC

两端各自构建相同版本。PC 的 Server 创建 Session ID，接收所有设备的样本。示例中 PC 运行 SSH 服务，板端能连接到它。把 PC_USER、PC_HOST 替换为实际账户和主机。WSL 的端口可达性需按现场网络核实。

```bash
# PC 或 WSL 的第一个终端
robotscope/scripts/run server --db robotscope/data/field.sqlite
# PC 的第二个终端
robotscope/scripts/run agent --device pc
# 板端的第一个终端，保留这个 SSH 会话
ssh -NT -o ExitOnForwardFailure=yes -L 127.0.0.1:19411:127.0.0.1:9411 PC_USER@PC_HOST
# 板端的第二个终端
robotscope/scripts/run agent --config robotscope/config/agent.json --device rk3576 --port 19411
```

在 PC 打开同一 Dashboard。反向可达场景也可由 PC 发起 SSH 反向端口转发。SSH 提供跨设备认证和加密，Agent 仅连接指定数字 IPv4 和端口。每个 Agent 生成启动实例 UUID，保留设备墙钟和单调时钟。网络方案已完成板内 TCP 多进程验证，验证范围见验收记录。[部署拓扑与协议](../docs/learning/RobotScope/16_软件架构.md)

## 机器人接口

在已经加载机器人环境的板端终端中运行。观察器沿用该终端的域和 RMW。快照用同目录原子替换，在同一主机交给 Agent；建议使用当前用户的运行时目录或 tmpfs。

```bash
source /opt/ros/humble/setup.bash
snapshot="${XDG_RUNTIME_DIR:-/tmp}/robotscope-$(id -u)/ros.json"
robotscope/scripts/run ros --output "$snapshot"
# 另一个板端终端，使用同一个 snapshot 路径
robotscope/scripts/run agent --device rk3576 --port 19411 --ros-file "${XDG_RUNTIME_DIR:-/tmp}/robotscope-$(id -u)/ros.json"
```

裸 run ros 默认使用 config/ros-lite.json，仅订阅白名单中有发布者的已识别摘要和结果，优先从视觉节点读取输入 FPS。Standard 或显式业务模式可查看更多 DDS 端点。使用 `--camera-topic` 或 `--business-topics` 后，还能查看所选相机或业务控制话题在观察器处的实际接收情况。传感器从订阅建立后开始判断超时。`/robot_vision/results`、`/vision/performance` 和 `/exploration/semantic_detections` 共享已有逐帧时间字段，按话题独立计算最近 120 条接收结果的分位数，受管 Remote 将排序和统计交给 PC。探索状态复用已有 YAML，巡检复用已有 JSON。迁移到其他机器人时可单独替换观察器的话题与解码表。[ROS 2 观察器](adapters/ros2/adapter.py) · [接口和 QoS](../docs/learning/RobotScope/12_ROS2与DDS诊断.md)

## 存储与故障

`run server --pre 60 --post 30 --max-mib 256 --keep-sessions 20` 指定窗口和历史预算。故障触发后，环形索引把同一设备实例的前后记录关联到 incident_id，窗口内重复告警合并，长时间连续告警按上限切段。窗口包含实际保留下来的监控样本。进程消失只说明两次观测间失去该实例，进程退出码、物理停车和内存泄漏原因需独立证据。

数据库使用 WAL、FULL 同步和批事务。历史配额优先回收早期已结束会话，只剩当前会话且容量不足时写线程进入 DEGRADED。实时视图仍能接收，新数据覆盖已满队列中的旧数据。大数据页、读者持有的 WAL 和清理事务会造成暂时占用，硬性文件系统边界可由独立分区设置。导出时使用同一个 SQLite 读事务。转移运行中的数据库可用 SQLite backup API，正常停服并完成 checkpoint 后也可复制主文件。诊断目录有独立预算。[历史与恢复](../docs/learning/RobotScope/14_SQLite与历史记录.md) · [故障黑匣子](../docs/learning/RobotScope/15_故障黑匣子.md)

## 诊断与验证

```bash
robotscope/scripts/run diagnose --help
# 用历史页面的会话编号、设备标识和该设备本地测试 PID 替换变量
robotscope/scripts/run diagnose perf-stat --db robotscope/data/field.sqlite --session "$SID" --device "$DEVICE" --pid "$PID"
robotscope/scripts/run diagnose gdb --safe-stopped --db robotscope/data/field.sqlite --session "$SID" --device "$DEVICE" --pid "$PID"
source /opt/ros/humble/setup.bash
ctest --test-dir robotscope/build --output-on-failure
OPENBLAS_NUM_THREADS=1 OMP_NUM_THREADS=1 .venv/bin/python robotscope/scripts/benchmark.py --out runs/robotscope-ab
```

诊断工具在目标 PID 所在主机显式执行。跨机采集时可以用离线数据库副本建立本地索引，集中存储时需把产物和 manifest 带回 PC。遥测网页提供只读查询，录制和独立域回放各有显式启用开关。GDB 的 `--safe-stopped` 表示操作者已选择仿真、测试进程或已安全停机设备。perf 工具需与现场内核和访问权限相容。[调试教程](../docs/learning/RobotScope/10_日志与GDB.md) · [perf 与网络诊断](../docs/learning/RobotScope/11_perf与性能剖析.md) · [实测验收与未验项](../docs/learning/RobotScope/17_测试与验证.md)

## 工程文件清单

| 路径 | 作用 |
|---|---|
| [CMakeLists.txt](CMakeLists.txt)、[COLCON_IGNORE](COLCON_IGNORE)、[.gitignore](.gitignore) | 独立构建、CTest 与 sanitizer 选项，隔离 ROS 工作区和本机产物 |
| [include/robotscope](include/robotscope) | common.hpp 管理配置和时间，collectors.hpp 声明采集器，queue.hpp 管理有界队列，wire.hpp 定义协议 |
| [src/core](src/core)、[src/collectors](src/collectors) | agent.cpp / common.cpp 负责采样、调度和配置，system.cpp / process.cpp / network.cpp 分别读取 Linux 系统、进程线程和网络 |
| [src/transport](src/transport) | client.cpp 连接、发送、重连，receiver.cpp 接收和分发连接，wire.cpp 编解码与处理部分读写 |
| [server](server) | app.py 管理 HTTP/SSE 和进程，hub.py 分发记录，history.py 写 SQLite，query.py 提供查询，observations.py 提供窗口、峰值趋势与会话统计，recorder.py 管理故障窗口 |
| [dashboard](dashboard) | index.html 与 style.css 定义导航、工具栏与设计 Token，app.js、core/ 管理上下文与请求，components/ 提供图表、表格、抽屉与时间轴，pages/ 与 collection.js 实现八个页面 |
| [agent.json](config/agent.json)、[adapter.py](adapters/ros2/adapter.py)、[hardware.cpp](adapters/rk3576/hardware.cpp) | 默认采集参数、ROS 观察器与板端驱动指标 |
| [scripts](scripts) | run 启动，export.py 导出，diagnose.py 归档诊断，benchmark.py 实施视觉开关对照 |
| [tests](tests)、[epoll_pipe.cpp](labs/epoll_pipe.cpp) | core.cpp、test_storage.py、test_ros.py、test_ros_loop.py、test_integration.py、dashboard_smoke.py 对应底层、数据库、适配器、DDS、协议联测和浏览器。另附独立 IPC/epoll 实验 |
| [vision/live.py](../vision/live.py)、[rosio.py](../vision/rosio.py)、[patrol.py](../vision/patrol.py) | 接收队列、解码、上一帧发布及编码计时、已有停车核验结果 |
| [explorer.hpp](../ros2_ws/src/autonomous_exploration/include/autonomous_exploration/explorer.hpp)、[explorer.cpp](../ros2_ws/src/autonomous_exploration/src/explorer.cpp) | 最近一次主规划调用耗时与有界状态转换序列 |
| [ros_node.hpp](../ros2_ws/src/autonomous_exploration/include/autonomous_exploration/ros_node.hpp)、[ros_node.cpp](../ros2_ws/src/autonomous_exploration/src/ros_node.cpp)、[ros_control.cpp](../ros2_ws/src/autonomous_exploration/src/ros_control.cpp)、[ros_output.cpp](../ros2_ws/src/autonomous_exploration/src/ros_output.cpp) | 已发布命令计数、零速时段、里程计反馈、状态序列化 |
| [专题文件目录](../docs/learning/RobotScope/README.md)、[学习入口](../docs/learning/README.md)、[根 README](../README.md)、[本模块说明](README.md) | 18 篇中文教程、9 张架构图、板端运行截图、验收和使用入口 |
| [探索包安装清单](../ros2_ws/src/autonomous_exploration/CMakeLists.txt) | 补装 semantic_fusion 已依赖的 semantic_columns，使干净安装能生成语义结果 |
| [benchmark-rk3576.json](../validation/robotscope/benchmark-rk3576.json) | 三次真实 RKNN 开关对照以及一次独立连续采样的汇总指标 |
