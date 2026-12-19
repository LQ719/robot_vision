# 每日使用手册

以下示例使用部署指南中的同版源代码。推荐一次只运行一个采集部署。不要同时运行原先会拉起本地整套服务的 `trace record`。每个终端都从指定目录执行。日常可直接使用[交付报告末章](delivery_report.md#修改完成后我应该怎么操作)。

## SLAM 运行总览

PC 负责提供浏览器页面，开发板负责采集。两端使用同版源码后强制刷新页面。只更新板端时旧网页仍只认识轮式和 IMU 里程计，显示的是局部轨迹，不能对齐全局规划。板端现有 `build-v31/trace-env.bash` 会调用源码环境脚本，优先选择 `~/ae-humble/install` 中已完成的 SLAM 构建。需要其他路径时指定 `AE_WORKSPACE`。

- 在总览检查定位坐标系为 `map`。实时位置来自 SLAM Toolbox 的 `/pose`，蓝线来自探索节点校正过的轨迹，粉线为当前计划。每条线最多保留 97 点并包含终点。过期或不同帧的数据不能补作实时位置。采集间隔拉长时，带接收时间的历史轨迹仍可查看。
- 补拍时，总览显示已完成、排队和跳过的站位数。排队数不含本站。原地环视的百分比只针对本站，里程可以保持不变。到达返航点后等待归档显示“已保存”。若显示“保存失败”，先检查探索节点日志。上报间隔长于 1 秒时页面列出实际配置间隔，采集器进入保护档时才标记“已降频”。带有“上次”的状态和进度仅供回看。
- 若仍有蓝线却显示“缺少当前任务状态”，先查 `/exploration/status` 的 `state`、`reason`，再核对板端 `remote-ros.json` 中同话题的年龄、接收和丢包计数。数据超过 2 秒不再作为当前状态。若本次上传在接收时有效而页面显示时已过期，页面会单列上次任务状态和接收时间，不延用过期位姿或指令。请以 ROS 终态与任务存档确认成败。Lite 开启 ROS 时默认每 250 毫秒生成一次观察快照，正常负载下每 500 毫秒上报一次，负载升高时仍会降频。
- Humble 且显式选择 `rmw_fastrtps_cpp` 时，观察器直接从 `/exploration/trajectory` 的 CDR1 字节流读取轨迹。先验证长度、帧和坐标，只构造绘图点，避免解析数千个 Python 位姿对象拖慢同线程的任务状态接收。损坏数据会丢弃并记录 `ros_decode_error`。其他环境保留标准消息订阅。完整轨迹仍供 RViz 和任务归档使用。
- 底图来自 `/exploration/map`，只为显示编码未知、自由和占据三类。单边超过 512 格、编码超过 16 KiB 或 Standard 进入降频保护时省略底图，仍可在 RViz2 查看完整地图。监控不会生成导航地图或发布 TF。
- 视觉计数在相机节点完成。切换任务时清空窗口，最近最多 32 帧统计输入与完成帧率。旧相机只提供推理耗时时，页面注明观察器收到的结果频率。无有效数据时显示缺测。空检测列表仍表示有新结果。
- NPU 卡片使用 RKNPU 分核统计。已具备固定只读授权的 RK3576 需要给板端 remote 增加 `--npu`，改参数后仅重启采集。查看 `/run/user/$UID/robotscope-$UID/remote-npu.json` 的 raw 和 mono_ms，核对快照正在更新。读取超时会丢弃慢样本并重试，过期不会补成 0%。空闲时两个核心实测均为 0% 是有效数据。频率和推理耗时不能单独证明核心占用率。
- 板端每次重启后，由 PC 重新建立 19411 到 9411 的 SSH 反向转发。若浏览器仍选中旧实例，在设备选择框切换到最新实例。SSE 已连接只表明浏览器能访问 PC 服务。

## 1. PC 开 Server，板端开轻量采集

按[部署指南第 3 节](deployment_guide.md#3-首选-ssh)依次启动 P1、P2、B1。Agent 先于业务启动可以看到启动阶段。已有业务在运行时可直接连接，未开启探针的进程仍有系统和 ROS 摘要。操作入口都支持 `--help`。

|运行方式|用途|示例，已在工程根目录并设置 ROBOTSCOPE_BIN|
|---|---|---|
|Remote Lite|日常，必要 Trace 和可选白名单摘要| `robotscope/scripts/run lite --device rk3576 --ros --npu --port 19411` |
|Remote Standard|更多常规话题、端点、线程与 socket 明细| `robotscope/scripts/run standard --device rk3576 --ros --npu --port 19411` |
|Remote Diagnostic|受控短时高频，自动到期| `robotscope/scripts/run diagnostic --device rk3576 --ros --npu --port 19411 --seconds 30` |
|Standalone Lite|PC 不在线，仅保留本机最新状态和告警| `robotscope/scripts/run standalone --device rk3576 --ros` |
|Local|同机开发，沿用旧 agent.json，可加 --profile lite| `robotscope/scripts/run local --device rk3576 --db robotscope/data/local.sqlite` |
|Recording|与采集档位独立，建议在 PC 运行| `robotscope/scripts/run recording --mode full --robot rk3576 --environment simulation --duration 60` |

以上是前台方式，Ctrl+C 停止。后台使用 `run start remote --profile lite` 等角色名，不用 `run start lite`。只要基础系统指标时还可以在 PC 前台运行 `robotscope/scripts/run server`，在板端前台运行 `robotscope/scripts/run agent --port 19411`。裸 Agent 不自动启动 Observer。额外业务 PID 用 --pid 或 --critical-pid，可重复指定。需要分核占用且已有只读权限时给 remote 加 --npu，无法读取时保留缺测，不将频率当负载。

## 2. 启动原有业务

以下使用项目原有仿真流程。仿真、模型、ROS 工作区及依赖需已准备好，板端与 PC 的 DDS 能双向发现。现场已有业务时跳过启动步骤。不要并行再启动同名控制器。

PC 仿真终端 P3，位于已有的仿真工作区。

```bash
cd ~/rk3576_robot/simulation_ws
source /opt/ros/humble/setup.bash
source install/setup.bash
export ROS_DOMAIN_ID=20 ROS_LOCALHOST_ONLY=0 RMW_IMPLEMENTATION=rmw_fastrtps_cpp
ros2 launch robot_bringup simulation.launch.py
```

板端首次无可用安装时，在独立目录构建原业务，避免覆盖旧 build 和 install。仅在完整机器人仓库进行，已安装对应 ROS 依赖、colcon 和模型的前提下执行。

```bash
cd ~/robot_vision/ros2_ws
source /opt/ros/humble/setup.bash
export CMAKE_PREFIX_PATH="$HOME/robot_vision/robotscope/build-tools/packages/prefix/usr:${CMAKE_PREFIX_PATH:-}"
colcon build --build-base build-scope --install-base install-scope --packages-select autonomous_exploration --cmake-args -DCMAKE_BUILD_TYPE=Release
```

板端 B2，用本次板上已有的安装或上一步构建的安装。Trace 名、系统用户与 B1 相同。设置环境只影响之后启动的进程。

```bash
cd ~/robot_vision/ros2_ws
source /opt/ros/humble/setup.bash
if test -f install-scope/setup.bash; then
  source install-scope/setup.bash
elif test -f ../robotscope/build-v31/ros-install/share/autonomous_exploration/local_setup.bash; then
  source ../robotscope/build-v31/ros-install/share/autonomous_exploration/local_setup.bash
  export PYTHONPATH="$HOME/robot_vision/robotscope/build-v31/ros-install/lib/autonomous_exploration:${PYTHONPATH:-}"
else
  source install/setup.bash
fi
export ROS_DOMAIN_ID=20 ROS_LOCALHOST_ONLY=0 RMW_IMPLEMENTATION=rmw_fastrtps_cpp
export ROBOTSCOPE_TRACE="rs-$(id -u)-exploration-$ROS_DOMAIN_ID"
ros2 launch autonomous_exploration exploration.launch.py localization:=slam
```

任务开始按工程原有运行流程由操作者决定。RobotScope 不发启动运动、速度或停止运动指令。为需要严格导航训练数据的仿真任务，在原 launch 命令结尾增加 `record_decisions:=true`。只测相机识别、没有启动上述探索服务时可改用已有通用检测服务。

```bash
cd ~/robot_vision
source /opt/ros/humble/setup.bash
export ROS_DOMAIN_ID=20 ROS_LOCALHOST_ONLY=0 RMW_IMPLEMENTATION=rmw_fastrtps_cpp
export ROBOTSCOPE_TRACE="rs-$(id -u)-exploration-$ROS_DOMAIN_ID"
./scripts/start-board
```

## 3. 识别来源与分析链路

PC P1 在浏览器进入 [工作台](http://127.0.0.1:9410/) 和 [全链路时延](http://127.0.0.1:9410/#latency)，或使用下列只读检查。

```bash
cd ~/robotscope-pc
curl -fsS http://127.0.0.1:9410/api/sessions | python3 -m json.tool
curl -fsS http://127.0.0.1:9410/api/devices | python3 -m json.tool
curl -fsS 'http://127.0.0.1:9410/api/records?device=rk3576&limit=1' | python3 -m json.tool
```

- 选当前会话，核对 `device=rk3576`、实例、metadata 中 aarch64、板型号和 boot_id。板端 B1 用 `cat /proc/sys/kernel/random/boot_id` 验证本次开机。只凭自定义设备名不能证明来源。
- 在「性能分析 → 全链路时延分析」选择同一个实例和任务，设置时间范围，查看均值、P50/P95/P99、最大值、超时率、样本量和完整性。查看趋势、直方图和累计分布，点异常任务进入瀑布图，核对 Trace ID、关键阶段、ROS 回调和故障时间窗。预算和异常含义见[时延分析](latency_profiler.md)。
- 先看有效数和缺失原因。只有末尾数十帧时，P99 很容易受单帧影响。缺失父阶段、丢弃或时钟不可比时先缩小范围并核对源时间。不能把接收抖动当成推理耗时，也不能把相邻故障当因果证据。
- Remote 的遥测连接只传指标和 Trace。电脑端可按下节单独开启任务图同步。需要完整历史任务或实验时，用 `--mission-root` 或 `--lab-root` 指向 PC 上已有的归档。

### 让导航页在任务结束后自动换图

新版探索入口默认使用 SLAM Toolbox。可在 `/exploration/status` 查验 `map_source: slam_toolbox` 和 `fixed_frame: map`。房间图显示物体位置、坐标和计数，轨迹图保留全部阶段。带“离线复核”的图来自已完成任务的原始帧，时间和里程沿用原任务。复核归档有新的目录编号，原任务仍可单独选择。板端操作见[归档复核](../../ros2_ws/src/autonomous_exploration/docs/room-semantics.md)。

已启用同步时，在 PC 打开 [自主探索](http://127.0.0.1:9410/#exploration)。核对“房间探索与物体统计”下的任务编号。点击大图可查看原尺寸，右侧“任务归档摘要”下的 `room-summary.png` 和 `trajectory-map.png` 分别下载原始语义图和轨迹图。“生成当前图层 PNG”会按当前勾选的图层重新绘制。任务已完成时不需要再次启动机器人。

若最新归档未出现，先在 PC 运行一次同步。以下使用示例板端地址和网页端口，请按现场地址调整。使用网页地址栏中的端口，遥测转发端口 19411 用于实时数据。

```bash
cd ~/robotscope-pc
python3 robotscope/scripts/sync_missions.py --board cat@192.168.137.229 --port 9410 --once
```

看到“已同步”后刷新并核对任务编号。单次同步只读取板端最新发布的统计图所属任务。早期任务可以在 PC 的任务归档下拉框中手选。需重载 SLAM 时保留板端完整目录，图片同步省略了 `slam.posegraph`、`slam.data` 等恢复文件。

在同一台设备上运行探索和网页服务时，确认 `--mission-root` 指向出图目录即可。实时模式打开「导航与控制 → 自主探索」，顶部「任务归档」默认选择「自动跟随最新任务」。手动选择具体任务会固定该归档，重新选择「自动跟随最新任务」即可恢复。暂停实时和历史回放期间不会自动切换任务。

若网页服务运行在 PC 上，先更新两端的 RobotScope 源码并启动电脑端实时服务。确认电脑可以免交互 SSH 登录鲁班猫，在 PC 上执行一次下列命令。将 `--port` 改为浏览器地址栏中的网页端口。板端工程默认位于登录用户的 `~/robot_vision`，其他路径可用 `--board-project` 指定。

```bash
cd ~/robotscope-pc
read -rp '鲁班猫 IPv4 地址 ' BOARD
python3 robotscope/scripts/sync_missions.py --enable-auto --board "cat@$BOARD" --port 9410
```

看到“已开启自动同步”后，可以关闭本次配置终端。刷新网页一次，确认任务归档选择了「自动跟随最新任务」。之后只需照常启动实时服务。电脑端会读取 `robotscope/data/mission-sync.json` 中的 SSH 目标、板端工程目录和本地任务归档目录，后台连接只在归档目录匹配时启动。连接中断后会在 5 秒后重试，持续断开时逐步延长到 60 秒。板端地址或归档目录改变后，重新执行配置命令。若要关闭自动同步，在同一工程执行 `python3 robotscope/scripts/sync_missions.py --disable-auto`，已有归档会保留。

电脑 SSH 需要手动输入密码时，可去掉 `--enable-auto` 临时运行，保持该终端开启，按 Ctrl+C 停止。两种方式任选其一。程序通过 SSH 读取鲁班猫已经发布的 `latest-room-summary.png`，启动时同步最新一份，之后每 2 秒检查一次链接。PC 先在临时目录收齐图片、地图、轨迹和摘要，再将新归档发布到网页服务正在使用的目录。已存在的同名任务会核对摘要，保留原始证据。这个工具不传逐帧检测、相机照片和原始传感器日志，也不补齐离线期间的全部历史任务。需要完整视觉证据时可单独复制对应的全量任务目录。

网页在前台每 4 秒检查一次归档列表，只有所选任务或文件版本变化才重新加载。若图未更新，先检查板端的 `readlink -f ~/robot_vision/ros2_ws/exploration_runs/latest-room-summary.png`，再核对导航页的同步状态、任务编号和顶部的自动跟随选项。任务未导出统计图时，电脑端不会凭遥测数据生成一张图。

## 4. 切换模式、调整订阅和查看日志

板端 B1 延续原环境，以下各段是不同操作，按需要选用。重启 Agent 会更换实例，中间可能丢失 Trace。切回 Lite 也无需重启业务。

```bash
cd ~/robot_vision
export ROBOTSCOPE_BIN="$PWD/robotscope/build-edge"
robotscope/scripts/run stop remote
robotscope/scripts/run start remote --profile standard --device rk3576 --ros --npu --port 19411
robotscope/scripts/run status remote
```

诊断用时限和每个受管子进程的 CPU 秒预算保护，60 秒窗口的预算为 15 CPU 秒。压力升高时仍会降级。不会自动启动 gdb、strace 或 perf。侵入式诊断只在确认安全停机或受控环境下按 `robotscope/scripts/run diagnose --help` 使用。

```bash
robotscope/scripts/run stop remote
robotscope/scripts/run diagnostic --device rk3576 --ros --npu --port 19411 --seconds 30
robotscope/scripts/run start remote --profile lite --device rk3576 --ros --npu --port 19411
```

PC 离线时也可继续保持 Remote 自动重连。明确不需要上传时再切 Standalone。

```bash
robotscope/scripts/run stop remote
robotscope/scripts/run start standalone --device rk3576 --ros
robotscope/scripts/run status standalone
rt="${RS_RUNTIME:-${XDG_RUNTIME_DIR:-/dev/shm}/robotscope-$(id -u)}"
python3 -m json.tool "$rt/standalone.json" | head -80
robotscope/scripts/run stop standalone
robotscope/scripts/run start remote --profile lite --device rk3576 --ros --npu --port 19411
```

Lite 的白名单包括视觉摘要、探索状态、/pose、/odom、/exploration/imu_odom、/exploration/trajectory、/exploration/global_path 和 /exploration/map。只订阅有发布者且类型匹配的话题。Lite 降频时仍保留位姿、轨迹和有大小上限的栅格预览。预热后按图周期刷新。Standard 允许已支持的雷达、IMU、TF、里程计、计划和指令等。图中可见不等于已订阅。默认不靠原始相机测 FPS。要短时测输入图像到达率，可单独在已 source ROS 的板端终端前台运行以下命令，避免与现有 Observer 重复计费。该命令不连接远端 Agent。

```bash
cd ~/robot_vision
tmp="$(mktemp -d)"
env -u ROBOTSCOPE_TRACE robotscope/scripts/run ros --camera-topic /camera/image_raw --output "$tmp/ros.json"
```

也可在启动 remote 时用 `--ros --subscriptions "$HOME/ros-lite.json"` 指向复制的策略文件，原子替换该文件后等待一次策略与图刷新，检查运行目录的 remote-ros.json 中图、速率和负载。未知话题需要增加对应安全解码器。无显式相机参数时不接受任意原始相机名。

运行目录默认在用户运行目录或 /dev/shm。改变 RS_RUNTIME 后所有 start、status、stop 要用同一值和用户。前台直接运行的 server、agent、local、preview、history 用 Ctrl+C。受管角色保存启动时钟、子 PID 和日志位置，停止只对核验过的同用户管理进程发信号。进程锁防止同一目录同角色重复运行。后台日志在下次启动时超过 1 MiB 会轮换一次，长期运行仍要关注空间。

```bash
rt="${RS_RUNTIME:-${XDG_RUNTIME_DIR:-/dev/shm}/robotscope-$(id -u)}"
robotscope/scripts/run status
tail -n 40 "$rt/remote.log"
```

## 5. PC 按需预览

PC P4 单独 source ROS，先确认 PC 能看到真实话题。下列命令从 PC SQLite 只读选择当前 Server 会话中最近一条 rk3576 样本，防止重启后选中旧实例。若无结果先检查 Dashboard。Server 必须已带相同 --preview-root。

```bash
cd ~/robotscope-pc
source /opt/ros/humble/setup.bash
export ROS_DOMAIN_ID=20 ROS_LOCALHOST_ONLY=0 RMW_IMPLEMENTATION=rmw_fastrtps_cpp
ros2 topic list -t
read -r sid inst < <(sqlite3 -readonly -separator ' ' robotscope/data/edge.sqlite "SELECT session,instance FROM records WHERE session=(SELECT id FROM sessions ORDER BY started_ms DESC LIMIT 1) AND device='rk3576' AND kind='sample' ORDER BY id DESC LIMIT 1")
test -n "$inst" && robotscope/scripts/run preview --session "$sid" --device rk3576 --instance "$inst" --output "$PWD/robotscope/data/preview" --raw-topic /camera/image_raw --raw-type image --width 640 --hz 1
```

在 Dashboard 的视觉页选择相机原图或标注。预览收到短租约才订阅。若使用已压缩输入，换为 `--raw-topic /robot_vision/camera/compressed --raw-type compressed`。标注默认 /robot_vision/preview/compressed。没有发布者就没有图像，不能由遥测恢复图像。Agent 降级时暂停发放预览租约。关闭页面并在 P4 按 Ctrl+C 退出。

## 6. PC 录制、验证及导出

PC P5 使用 PC 本地磁盘。先检查 `config/collection.json` 中的环境、映射和预算及对应发布者。示例仅针对仿真。实际现场使用 real_robot 配置并核对映射。预留至少 2 GiB，示例将本次配额设置为 4 GiB。默认不主动打开控制通道。不要把传感器原始数据塞进遥测链路。

```bash
cd ~/robotscope-pc
source /opt/ros/humble/setup.bash
export ROS_DOMAIN_ID=20 ROS_LOCALHOST_ONLY=0 RMW_IMPLEMENTATION=rmw_fastrtps_cpp
df -h robotscope/data
ros2 topic list -t
sid="$(sqlite3 -readonly robotscope/data/edge.sqlite 'SELECT id FROM sessions ORDER BY started_ms DESC LIMIT 1')"
run_id="rec-$(date +%Y%m%d-%H%M%S)"
folder="$PWD/robotscope/data/sessions/rk3576/$run_id"
test -n "$sid" && robotscope/scripts/run start recording --robot rk3576 --session "$run_id" --mode full --environment simulation --free-mib 2048 --quota-mib 4096 --telemetry-db "$PWD/robotscope/data/edge.sqlite" --telemetry-session "$sid"
robotscope/scripts/run status recording
```

录完在同一终端执行。停止会等待提交和收尾。verify 后检查 recording.json 各话题 written、dropped 和 dds_reported_lost。清单完好不能证明发布者的每一帧都经 DDS 到达。

```bash
robotscope/scripts/run stop recording
robotscope/scripts/run collection verify "$folder"
python3 -m json.tool "$folder/recording.json" | head -100
robotscope/scripts/run collection list
```

具备有效专家决策时才能导出严格训练样本。目标目录必须是新目录。

```bash
robotscope/scripts/run collection dataset "$folder" --out "$PWD/robotscope/data/dataset-$run_id"
```

可选的原有 `robotscope/scripts/run collection spool --help` 支持关键记录分段、哈希确认和限速补传，需另配可达的 PC 目录与 SSH 权限。[原有补传说明](../../docs/learning/RobotScope/数据采集与训练/04_背压补传与故障黑匣子.md)。它不能补回 PC 没有收到的所有原始图像。录制与 Lite 降级独立，遇到主业务延迟恶化应优先停录。

## 7. 正常停止及历史回放

先在 PC 停录制、预览。板端 B1 执行以下命令，独立业务按原操作流程管理，监控停止不会向其发信号。

```bash
cd ~/robot_vision
robotscope/scripts/run stop remote
robotscope/scripts/run stop standalone
robotscope/scripts/run status
```

PC P2 按 Ctrl+C 结束转发。PC P1 停止 Server，再导出最新会话并用历史服务回放。历史打开后选日期、设备和实例，在故障窗口查看事件前后记录。需要其他会话时用 `--session` 指定 ID。历史进程按 Ctrl+C 结束。

```bash
cd ~/robotscope-pc
robotscope/scripts/run stop server
robotscope/scripts/run status
db="$PWD/robotscope/data/edge.sqlite"
dir="$(mktemp -d "$PWD/robotscope/data/export-XXXXXXXX")"
robotscope/scripts/run export --db "$db" --format report --output "$dir/report.txt"
robotscope/scripts/run export --db "$db" --format json --output "$dir/records.json"
robotscope/scripts/run export --db "$db" --format csv --output "$dir/records.csv"
robotscope/scripts/run bench report --db "$db" > "$dir/trace.json"
echo "$dir"
robotscope/scripts/run history --db "$db" --port 9410
```

导出 JSON/CSV 是记录流，Trace 统计另用 bench report。保留完整 SQLite 和录制清单才可复查原始明细。大库先按会话或起止毫秒缩小导出范围。
