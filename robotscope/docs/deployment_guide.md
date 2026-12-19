# 首次部署与配置

推荐 PC Ubuntu 22.04 x86_64 或 WSL2 Ubuntu，板端 LubanCat 3 ARM64 Linux。使用 Bash、Python 3.10、CMake ≥3.16、C++17 和支持 pidfd 的 Linux。下文 PC 目录为 `~/robotscope-pc`，板端为 `~/robot_vision`，均包含 `robotscope/`。命令按各自终端从上到下执行。使用其他目录时先改对应的 cd。板端已有本次工作区，无需覆盖或重置。全流程可直接看[交付报告末章](delivery_report.md#修改完成后我应该怎么操作)。

```mermaid
flowchart TD
  C[分发同版源代码] --> P[x86_64 PC 原生 Release 编译]
  C --> B[ARM64 板端原生 Release 编译]
  P --> S[PC 启动 Server]
  S --> T{网络方式}
  T --> R[PC 发起 SSH 反向转发]
  T --> L[可信私网指定 IP 和白名单]
  R --> V[板端 check 验证 Pong]
  L --> V
  B --> V
  V --> E[Agent 与可选 Observer]
  E --> A[同用户同 Trace 名启动业务]
  A --> D[PC 浏览器核对设备及链路]
```

## 1. 准备同版代码

板端在当前工作区打包。交付时已生成这个包，重新修改后可再打包。仅包含 RobotScope 源码、文档和测试，不包含用户数据库、构建目录、模型和 ROS 工作区。

```bash
cd ~/robot_vision
mkdir -p robotscope/build-edge
git ls-files -z --cached --others --exclude-standard -- robotscope | tar --null -T - -czf robotscope/build-edge/robotscope-edge-src.tar.gz
sha256sum robotscope/build-edge/robotscope-edge-src.tar.gz
ip -br -4 addr
```

PC 选择一个全新的目录，使用可登录的板端账号。以下以本机的 cat 为例。首次 SSH 连接先核对板端主机密钥指纹。如已经有同一版本完整源码可直接在其根目录操作。

```bash
read -rp '鲁班猫 IPv4 地址 ' BOARD
mkdir ~/robotscope-pc && cd ~/robotscope-pc
scp "cat@$BOARD:robot_vision/robotscope/build-edge/robotscope-edge-src.tar.gz" .
sha256sum robotscope-edge-src.tar.gz
tar -xzf robotscope-edge-src.tar.gz
```

若两端校验值不同，先重新传输。远端 optimization 不包含本地未提交变更，单独 clone 不会获得此版本。已有目录请改用空目录，不要覆盖。PC 只用模块包即可运行接收、分析和 Dashboard，旧任务归档、仿真及完整仓库集成测试另需原工程和数据。

## 2. 分架构原生构建

PC 终端使用系统 Python。Server 无需 ROS、Node、pip 或 RKNN。Pillow 和 PyYAML 用于图像、地图、报表等，SQLite 随系统 Python 提供。zlib 缺失时回退到未压缩。

```bash
cd ~/robotscope-pc
uname -m
sudo apt update
sudo apt install -y build-essential cmake git nlohmann-json3-dev zlib1g-dev python3 python3-yaml python3-pil sqlite3 openssh-client curl iproute2
cmake -S robotscope -B robotscope/build-edge -DCMAKE_BUILD_TYPE=Release -DBUILD_TESTING=OFF
cmake --build robotscope/build-edge -j2
export ROBOTSCOPE_BIN="$PWD/robotscope/build-edge"
robotscope/scripts/run server --help
```

板端终端安装系统依赖。若已通过 SSH 登录无需再安装 SSH 服务。当前板上已备好离线 nlohmann_json 前缀，可跳过已满足的 apt 步骤。前缀不存在时 CMake 会查系统包。

```bash
cd ~/robot_vision
uname -m
sudo apt update
sudo apt install -y build-essential cmake git nlohmann-json3-dev zlib1g-dev python3 python3-yaml python3-pil python3-numpy iproute2 ethtool util-linux openssh-server
cmake -S robotscope -B robotscope/build-edge -DCMAKE_BUILD_TYPE=Release -DCMAKE_PREFIX_PATH="$PWD/robotscope/build-tools/packages/prefix/usr" -DBUILD_TESTING=ON
cmake --build robotscope/build-edge -j2
export ROBOTSCOPE_BIN="$PWD/robotscope/build-edge"
robotscope/scripts/run remote --help
robotscope/scripts/run check --nic eth0
```

不要跨架构复制二进制。每个运行终端都应重新导出 `ROBOTSCOPE_BIN`，省略时沿用旧目录 `robotscope/build`。构建时用系统 Python，原工程 `.venv` 用于已有识别服务和 vision 基准。

**仅需 ROS 时**，先使用与已有机器人相同的 ROS 2 Humble 安装和消息包。在已配置 ROS 软件源的 Ubuntu 上，板端 Observer 和 PC 预览、录制所需的常用包可按需安装。已有 Humble 的设备先运行下面的检查，缺少对应功能再安装，纯系统采集不用此步骤。

```bash
sudo apt install -y ros-humble-ros-base ros-humble-rmw-fastrtps-cpp ros-humble-rosidl-runtime-py ros-humble-common-interfaces ros-humble-tf2-msgs ros-humble-rosgraph-msgs ros-humble-action-msgs ros-humble-rosbag2 ros-humble-rosbag2-py python3-numpy python3-yaml python3-pil
source /opt/ros/humble/setup.bash
python3 -c 'import rclpy, rosidl_runtime_py, sensor_msgs, rosbag2_py, yaml, PIL'
```

工程自定义消息还需 source 对应 install/setup.bash。主业务原有安装、模型、Gazebo 和仿真工作区见[主工程](../../README.md)。本次没有改驱动或替用户安装系统服务。

## 3. 首选 SSH

PC 终端 P1，HTTP 只监听 127.0.0.1:9410，Receiver 只监听 127.0.0.1:9411。Server 后台启动时需保持用户会话，日志路径见命令输出。

```bash
cd ~/robotscope-pc
export ROBOTSCOPE_BIN="$PWD/robotscope/build-edge"
mkdir -p robotscope/data/preview
robotscope/scripts/run start server --server-config robotscope/config/server.json --db "$PWD/robotscope/data/edge.sqlite" --preview-root "$PWD/robotscope/data/preview"
robotscope/scripts/run status server
robotscope/scripts/run check --port 9411
curl -fsS http://127.0.0.1:9410/api/devices
```

PC 终端 P2 持续运行。允许 PC 出站到板端 SSH 端口，板端 SSH 服务需允许该账号远程端口转发。无需对局域网开放 9410、9411、19411。不要打开 GatewayPorts。由 PC 发起的 [OpenSSH 远程端口转发](https://man.openbsd.org/ssh.1)在板端回环地址监听，PC 连接自己的 Receiver。加密会额外消耗两端 CPU。

```bash
read -rp '鲁班猫 IPv4 地址 ' BOARD
ssh -NT -o ExitOnForwardFailure=yes -o ServerAliveInterval=15 -o ServerAliveCountMax=3 -R 127.0.0.1:19411:127.0.0.1:9411 "cat@$BOARD"
```

以下 RK3576 命令的 `--npu` 使用已有的分核只读权限。未配置该权限时可以省略，负载会显示不可用。仅凭设备频率无法计算核心忙碌率。

板端终端 B1 测试并启动，已有业务在其他域时将下方环境与业务保持一致。无 ROS 就跳过 source 并移除 `--ros`。独立业务终端的 Trace 环境见[使用指南](user_guide.md)。

```bash
cd ~/robot_vision
source /opt/ros/humble/setup.bash
export ROBOTSCOPE_BIN="$PWD/robotscope/build-edge"
export ROS_DOMAIN_ID=20 ROS_LOCALHOST_ONLY=0 RMW_IMPLEMENTATION=rmw_fastrtps_cpp
export ROBOTSCOPE_TRACE="rs-$(id -u)-exploration-$ROS_DOMAIN_ID"
robotscope/scripts/run check --port 19411
robotscope/scripts/run start remote --profile lite --device rk3576 --ros --npu --port 19411
robotscope/scripts/run status remote
```

回显 `RSCP v1 Pong` 仅验证协议握手。启动后应在 PC 浏览器打开 [Dashboard](http://127.0.0.1:9410/) 看设备、序号与心跳。PC 不需启动 Agent。启动成功仅代表进程已就绪，初次心跳可能需要数秒。

## 4. 备选可信局域网直连

先在各自机器运行 `ip -br -4 addr`。选择可路由的实际接口 IP，避开 docker、回环及不通的 WSL 虚拟地址。PC 防火墙仅允许板端实际源 IP 入站 TCP 9411，并限制到对应接口。只在隔离或可信网络使用，协议没有 TLS、身份认证或防篡改能力，IP 白名单不能替代加密。不要向公网映射端口。切换前先停止板端 remote，再停 P2 和 PC server。

PC P1 执行以下命令。只接受 RFC1918 单个 IPv4，禁止通配绑定。HTTP 始终留在 PC 回环。

```bash
cd ~/robotscope-pc
export ROBOTSCOPE_BIN="$PWD/robotscope/build-edge"
ip -br -4 addr
read -rp 'PC 私网 IPv4 ' PC
read -rp '板端私网 IPv4 ' BOARD
mkdir -p robotscope/data/preview
robotscope/scripts/run start server --server-config robotscope/config/server.json --db "$PWD/robotscope/data/edge.sqlite" --preview-root "$PWD/robotscope/data/preview" --telemetry-bind "$PC" --allow-peer "$BOARD"
```

板端 B1 使用上节环境。

```bash
cd ~/robot_vision
read -rp 'PC 私网 IPv4 ' PC
ip route get "$PC"
robotscope/scripts/run check --host "$PC" --port 9411
robotscope/scripts/run start remote --profile lite --device rk3576 --ros --npu --host "$PC" --port 9411
```

**Windows 与 WSL2** 建议 P1 和 P2 都在同一发行版内执行，先在 WSL 内用 curl 测试，再用 Windows 浏览器访问 localhost:9410。默认 NAT 下板端未必能访问 WSL 的地址，优先反向转发。镜像网络也要检查 Windows 与 Hyper-V 防火墙。DDS 对播组、发现和 UDP 有独立要求，连接 SSH 后仍需在 PC 上验证话题，见 [WSL 网络说明](https://learn.microsoft.com/en-us/windows/wsl/networking)。

## 5. 配置参考

JSON 文件在 `robotscope/config/`。直接调用 Agent 的 `--config` 必须放在首参数。Remote 的 `--config` 指定完整文件，未给的字段用 C++ 默认值，不自动合并 Lite。建议复制对应档位再改。CLI 的 host/port 和设备名覆盖文件。监护进程按角色写入私有运行目录，角色决定 standalone。单位为基础 tick 的配置均为整数。Lite 通过管理脚本启用 --ros 且没有 --config 时，Agent 基础周期为 500 ms，以配合约 1 Hz 的探索状态和 250 ms 的观察器快照。进程、网络和磁盘等较重项目仍按原来的秒数采集，压力保护可降频。

|字段|Lite / Standard / Diagnostic|含义和合法范围|
|---|---|---|
|interval_ms|1000 / 1000 / 250|基础周期 100–60000 ms，日常 1000。关键进程存活随此周期|
|cpu_every、memory_every|1、1 / 1、1 / 1、1|每 1–600 tick 刷新，建议 1|
|process_every、network_every|2、2 / 2、2 / 1、4|进程 CPU/RSS 和接口，1–600|
|disk_every、hardware_every、thermal_every|5、3、5 / 2、3、5 / 4、4、4|磁盘、加速器、温度，1–600|
|threads_every、sockets_every|0、0 / 10、10 / 4、20|线程明细及 socket 统计，0 关闭，1–600 启用|
|fd_every、discover_every|30、30 / 30、30 / 20、40|FD 及按名称发现，1–600。已知 PID 可用 --critical-pid 立即纳入|
|host、port、self、critical_names|127.0.0.1、9411、true、exploration_node|数字 IPv4，端口 1–65535，是否监控自身，关键进程名数组。按实际 comm 配置|
|queue、alerts|8、8 / 16、16 / 16、8|普通 1–128，优先 1–64。不要用增大队列掩盖慢写|
|batch_ms、batch_bytes、batch_frames|100、65536、16，诊断 40 ms|Trace 组批窗口 1–500 ms、49172–524288 字节、1–64 帧，任一满足即发，另有 Ping|
|compression、compress_min|true，4096 / 1024 / 1024|协商后且压缩变小才采用，阈值 1024–524288 字节|
|max_age_ms、retry_ms|5000、100|积压普通数据及 Trace 限龄 100–60000 ms，追赶间隔 10–500 ms。告警另行有界重试。建议 max_age_ms 大于 batch_ms 与正常往返延迟之和|
|adaptive、trigger、recover、dwell_ms|true、3、6、10000|连续升压 1–60 次，恢复 1–120 次，驻留 100–600000 ms|
|cpu_warn、core_warn、psi_warn、mem_warn|90 / 95 / 95，其余 98、20、90|整机、单核、PSI some avg10、内存百分比各 1–100|
|agent_warn、temp_warn|5 / 5 / 10，80|单核口径 1–800%，温度 30–120 °C|
|fps_min、plan_warn_ms、control_warn_ms|均 0|关闭未标定阈值。FPS 0–1000，时间 0–60000 ms。按真实任务设定，缺测不会补零|
|diagnostic_seconds|0 / 0 / 60|受管 Remote Diagnostic 用 --seconds 1–600，建议 30–60。不要把诊断配置作为长期常驻配置|

`ros-lite.json` 和 `ros-standard.json` 支持运行中更新。graph_seconds 为 15 / 10，范围 1–300 秒，发现预热后生效。snapshot_ms 分别为 250 / 1000，范围 250–2000。selected_graph 为 true / false，控制是否仅查询所选端点。allow 可省略，默认全部已识别候选，deny 和 enabled=false 优先。topics 的 essential 控制降级保留。depth 为 1–32，reliability 选 best_effort 或 reliable，durability 选 auto、volatile 或 transient_local。推荐从范例复制，按发布者的 QoS 设定，不接受未知话题或未知字段。

`server.json` 由 --server-config 加载，命令行优先。port 默认 9410，可用 0 自动分配。telemetry_bind、allow_peer、telemetry_port 见网络章节。timeout_ms 5000，范围 200–60000。故障前后 pre/post 为 60/30 秒，各 0–3600。max_mib 2048、keep_sessions 20，均为正整数，约束历史回收，当前会话和 WAL 可能超额。未加载文件的旧 Server 默认 256 MiB。stale_periods 3，范围 1–30，控制实时值过期。数据目录实际容量应单独监控。

## 6. 可选资源隔离

Remote / Standalone 给监控子树 nice 至少 5，存在 ionice 时尝试 idle。--small-cores 从当前亲和性允许的 CPU 读取 cpu_capacity，缺失再看最高频率，无法区分时拒绝猜测。它不会操作业务线程。板端有 systemd 用户会话时，可改用下列方式，勿与手工 remote 同时运行。示例服务指定当前工程目录、域 20 和 SSH 端口。先核对路径，按需在用户单元设置额外 ROS 环境。此操作由用户选择执行，不会自动开机启动。

```bash
cd ~/robot_vision
robotscope/scripts/run stop remote
mkdir -p ~/.config/systemd/user
install -m 644 robotscope/config/robotscope.{slice,service} ~/.config/systemd/user/
systemctl --user daemon-reload
systemctl --user start robotscope.service
systemctl --user status robotscope.service
cg="$(systemctl --user show robotscope.slice -p ControlGroup --value)"
grep -H . "/sys/fs/cgroup$cg"/{cpu.max,cpu.weight,memory.high,memory.max,io.weight,pids.max}
journalctl --user -u robotscope.service -n 40
systemctl --user stop robotscope.service
```

示例 slice 设 CPUWeight/IOWeight 20、CPUQuota 为单核的 40%、MemoryHigh 160 MiB、MemoryMax 256 MiB、TasksMax 64。按实测峰值留余量，触限时可能终止监控。用户控制器未委派、调度器不支持 IO 权重时这些值未必生效。以实际 cgroup 文件为准。本板当前用户只见 memory 和 pids 委派，未验证 CPU/IO 硬限制。Recording 需单独预算，见[使用指南](user_guide.md)。
