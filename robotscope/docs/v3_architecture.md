# V3 架构与部署

[改造前审查](v3_architecture_audit.md) · [分析操作](latency_profiler.md) · [线协议与 API](trace_protocol.md) · [验收](v3_acceptance_report.md)

## 从采集到分析

|职责|V2.1|V3.0|
|---|---|---|
|系统和硬件|C++17 Agent 周期读取 Linux、进程、硬件及 ROS 快照|保留采集器，补充调度能力、缓存龄期和按需详细统计|
|业务计时|视觉结果和 Topic 窗口统计，无法回溯所有单帧|Python、C++ 将实际时间区间送入有界队列，批量投递给同 UID 的 Agent|
|传输|带心跳、重连的 RSCP 遥测连接|普通采样保持独立，Trace 使用同端口的另一个 TCP 连接。双方支持时协商压缩|
|存储|一个 Hub、Writer、故障记录器和 SQLite 库|共用同一会话，单独限制 Trace 队列，保存明细、分钟摘要、规则和保护范围|
|查询|快照时间窗、历史分布、实验文件|共享 12 类 107 个指标、近秩分位数和在线方差，按进程、模型、后端、话题和运行批次分组|
|前端|6 组 19 项，页面含重复的资源和任务信息|5 组 10 个入口，旧书签选择子视图。全链路页只挂载选中的分析组件|

```text
/proc、sysfs、ROS 观察器快照 ── Agent 普通通道 ──┐
视觉、规划、控制探针 ── 本机数据报 ── Agent 追踪通道 ──┤
                                                    ↓
                                         Receiver → Hub → SSE
                                                    ├→ 规则与原故障记录器
                                                    └→ Writer → SQLite
浏览器 ← 本地 HTTP ← 只读查询、任务文件和实验归档 ──────────────┘
```

ROS 观察器仍被动订阅。页面通过一条 SSE 接收运行状态，按当前设备、实例和时间窗读取已经落库的追踪。探针不会在业务线程中发 TCP、查数据库或直接绘图。此方案允许丢弃观测数据，不能保证硬实时或断网补传所有事件。采集模块原有的关键数据补传策略保持独立。

|导航组|职责与合并|
|---|---|
|实时观测|运行总览、系统资源、ROS 2 与通信。进程与线程归入系统资源，网络与机器人通信共用入口|
|性能分析|全链路时延分析、实验与性能对比。性能归档、训练与评估在实验组中|
|机器人业务|导航与控制含探索、地图、路径和巡检。视觉与感知查看检测、图像和语义结果|
|故障诊断|故障分析工作台共用事件时间线、诊断报告和黑匣子|
|数据与管理|会话与数据管理含历史、数据采集和归档导出。设备与配置显示运行参数|

## 本机安装

以仓库根目录为工作目录。需要 CMake、C++17、nlohmann_json、Python 3.10、SQLite JSON1，压缩使用可选 zlib。依赖包与 PC 隧道见[启动手册](../README.md)。本机已有的离线依赖前缀可直接供 CMake 使用。标准系统安装可省去 `-DCMAKE_PREFIX_PATH`。

```bash
cd /home/cat/robot_vision
source /opt/ros/humble/setup.bash
cmake -S robotscope -B robotscope/build-v3 -DCMAKE_BUILD_TYPE=Release -DCMAKE_PREFIX_PATH="$PWD/robotscope/build-tools/packages/prefix/usr"
cmake --build robotscope/build-v3 -j2
export ROBOTSCOPE_BIN="$PWD/robotscope/build-v3"
export SCOPE_BIN="$ROBOTSCOPE_BIN"
robotscope/scripts/run local --device rk3576 --db robotscope/data/v3-live.sqlite --lab-root robotscope/docs/evidence/lab
```

打开 [Dashboard](http://127.0.0.1:9410/#latency)。HTTP、TCP 默认监听 127.0.0.1 的 9410、9411。可指定 `--port 0` 和一个空闲的 `--telemetry-port`。同一数据库只允许一个实时写入者。Ctrl+C 正常停止。只读回放无需重新编译或启动 ROS。

## 开启时延分析

在同一台设备的观察器、业务程序、Agent 启动前设置相同的 `ROBOTSCOPE_TRACE`。每台设备使用自己的本机通道名。已启动的进程不会追溯补录。下面两组命令分开执行，在同一隔离域使用已经授权的测试输入，避免同一设备启动两个绑定相同通道的 Agent。

```bash
source /opt/ros/humble/setup.bash
export ROS_LOCALHOST_ONLY=1 ROS_DOMAIN_ID=161 ROBOTSCOPE_TRACE="rs-$UID-v3"
snapshot="${XDG_RUNTIME_DIR:-/tmp}/robotscope-$(id -u)/ros.json"
robotscope/scripts/run ros --output "$snapshot"
```

```bash
export ROBOTSCOPE_BIN="$PWD/robotscope/build-v3" ROBOTSCOPE_TRACE="rs-$UID-v3"
snapshot="${XDG_RUNTIME_DIR:-/tmp}/robotscope-$(id -u)/ros.json"
robotscope/scripts/run local --ros-file "$snapshot" --db robotscope/data/v3-profile.sqlite --device rk3576 --lab-root robotscope/docs/evidence/lab
```

本机观察器使用 ROS 2 Humble。视觉业务依赖项目虚拟环境、相应模型与后端。探索节点需重编译后继承环境变量，编译及隔离域测试见[回归命令](v3_tests.md)。仅运行上两条命令不会产生图像或控制任务。没有业务输入时可以单独执行[视觉基准](latency_benchmark.md)并回放独立结果。

- 常驻监控可取消 `ROBOTSCOPE_TRACE` 和 `ROBOTSCOPE_SCHED_SECONDS` 后重新启动，保留原系统快照。
- 事件级分析可用 `--latency-config` 提供[预算和采样策略](latency_profiler.md)。临时深度调度采集使用 `ROBOTSCOPE_SCHED_SECONDS`，有效范围为 1 到 3600 秒。到期自动关闭。
- 导航和训练数据沿用原[采集档位](../README.md#传感器录制回放与导航训练)，启用追踪不会授权录制、运动或回放。
- 多机使用[SSH 转发](../README.md#pc--wsl-与-rk3576)。先升级接收器与服务端，再逐台更新 Agent。只有全部就绪后才启用 Trace。设备时钟与网络的验收要求见[时钟章节](clock_sync.md)。

## 升级与回滚

1. 记录原版本、配置、二进制路径和业务节点版本，保留可直接使用的旧构建。先在副本演练。SQLite 采用 WAL，使用 backup API 一致复制。下例只读原库，目标文件已存在时退出。
2. 回放旧文件无需写迁移。首次实时启动 V3 会创建新会话并以 `CREATE TABLE IF NOT EXISTS` 增加四张表及索引，表名见[协议](trace_protocol.md)。不会从旧快照生成历史 Trace。给大库预留 WAL 和写页余量。验收时 192 MiB 旧库副本以 512 MiB 配额升级，前后记录、事件和故障数量见[结果](evidence/migration.txt)。
3. 回滚时先停新进程，另存新增运行记录，取消两个追踪环境变量，切回旧二进制、旧业务节点和原数据库，恢复旧服务。新库可单独用 V3 只读回放，旧版无法解释新增追踪字段。无需删表或改写用户历史。

```bash
python3 - <<'PY'
from pathlib import Path
from contextlib import closing
import sqlite3
src = Path("robotscope/data/field.sqlite")
dst = src.with_name("field-v3-copy.sqlite")
with dst.open("xb"):
    pass
with closing(sqlite3.connect(src.resolve().as_uri() + "?mode=ro", uri=True)) as a, closing(sqlite3.connect(dst)) as b:
    a.backup(b)
    assert b.execute("PRAGMA quick_check").fetchone() == ("ok",)
PY
robotscope/scripts/run history --db robotscope/data/field-v3-copy.sqlite --port 0
```
