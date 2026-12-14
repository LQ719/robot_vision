# A–G 对照与长期验证

先看[本轮结果和限制](performance_optimization.md)。以下实验均由操作者在受控环境启动。板端 vision 会用实际 NPU、内存和 DDS，不能与正在执行的机器人任务争抢资源。先按原业务流程确保现场已停机，停止额外监控和录制。脚本不向运动话题发送命令。

## 1. 可直接复测的板上对照

需要完整工程、已配置的 `.venv`、模型和 `assets/meeting.jpg`，并有同一提交的 Git 历史。程序使用原检测服务和板上 ROS 2 Humble、rclpy、OpenCV、NumPy、RKNN Lite2 与 rosbag2_py。默认 ROS_LOCALHOST_ONLY=1 和独立域 209，选一个没有其他进程的域。开测前核实磁盘容量。G 按帧写入，长轮次需按实测吞吐预留空间。本次使用 tmpfs，现场录制优先用 PC 本地独立磁盘。

板端测试终端 T1 从工程根目录执行。不要覆盖当前目录，旧程序在独立归档构建。每次用新输出目录。

```bash
cd ~/robot_vision
source /opt/ros/humble/setup.bash
export ROBOTSCOPE_BIN="$PWD/robotscope/build-edge"
export OPENBLAS_NUM_THREADS=1 OMP_NUM_THREADS=1
export ROS_LOCALHOST_ONLY=1 ROS_DOMAIN_ID=209
.venv/bin/python -c 'import cv2,numpy,rclpy,rosbag2_py,rknnlite'
test -r assets/meeting.jpg
cmake -S robotscope -B "$ROBOTSCOPE_BIN" -DCMAKE_BUILD_TYPE=Release -DCMAKE_PREFIX_PATH="$PWD/robotscope/build-tools/packages/prefix/usr" -DBUILD_TESTING=ON
cmake --build "$ROBOTSCOPE_BIN" -j2
exp="$(mktemp -d "$HOME/robotscope-bench-XXXXXXXX")"
git archive c6c4c1a robotscope | tar -xf - -C "$exp"
cmake -S "$exp/robotscope" -B "$exp/robotscope/build" -DCMAKE_BUILD_TYPE=Release -DBUILD_TESTING=OFF -DCMAKE_PREFIX_PATH="$PWD/robotscope/build-tools/packages/prefix/usr"
cmake --build "$exp/robotscope/build" -j2
df -h "$exp"
robotscope/scripts/run bench vision --domain 209 --backend npu --groups ABCDEFG --seconds 20 --rounds 1 --seed 123 --old-root "$exp/robotscope" --out "$exp/final"
robotscope/scripts/run bench vision --domain 209 --backend npu --groups ACD --seconds 20 --rounds 2 --seed 319 --old-root "$exp/robotscope" --out "$exp/repeat"
echo "$exp"
```

只有新代码时省略 B/C 和 --old-root，可用 `robotscope/scripts/run bench vision --groups ADE --seconds 20 --out "$exp/new-only"`。没有可用 NPU 时可选择 --backend cpu，需原项目 ONNX 权重和运行时，结果不可当作板端 NPU 数据。脚本限制 5–3600 秒，1–30 轮，含 F 的窗口最多 560 秒，为预热与退出预留 40 秒。F 也有独立 CPU 秒数上限，超时或子进程异常将报错。G 受原始录制配额限制，不能盲目加长窗口。

|组|运行内容|板端 CPU 计费|
|---|---|---|
|A|监控关闭，业务探针关闭|零个监控进程，保留同样的测试采样器|
|B|旧 Local 与旧 Observer|Local 进程树含 Server、Receiver、Agent，加 Observer|
|C|旧 Remote 与旧 Observer|Agent、Observer|
|D|新 Remote Lite，--ros|监督、Agent、Observer|
|E|新 Remote Standard，--ros|同 D|
|F|新 Remote Diagnostic，--ros|同 D，限时，未附加外部深度工具|
|G|D 加独立 Recording full|板端同 D，PC 角色另录映射后的测试相机|

每轮随机打乱，记录所用命令中的 seed。保留操作系统、频率策略、图像、权重和二进制哈希供核对。seed 由命令指定，目录顺序和 summary.json 中 trials 可复核。检测输入采用原固定图，目标 15 Hz，输出上限 8 Hz。收到 48 条结果后开始窗口。输出 FPS 由首末收包跨度和间隔数计算，延迟由检测服务内部的原始单调测量计算。测量进程为每组单独启动，窗口起止有启动和调度偏差，原始窗口秒数见 window_s。关掉其他负载，保持同一散热、调频策略、输入和任务，记录室温，轮间恢复到相近温度。

- `summary.json` 含分组总览。每组 measurements.json 是测量窗口业务序列，proc/proc.jsonl 为进程样本，proc/summary.json 为资源增量。非 A 另有 history.sqlite、子进程日志和 telemetry 摘要。G 检查清单和相机写入数。丢失、权限受限或额外计费应记录，不能只挑有利轮次。
- Agent、Observer 及其进程树 CPU 以单核 100% 计。系统 cpu 与每个 cpuN 单独计算。线程切换和唤醒取前后都有计数的线程。采样开始时通过 PPID 一次发现进程树，按 start_ticks 核验实例。后起的子进程不追踪，changed_pids 非零或管理器重启需分段重测。A 无进程计数时可能返回 null。
- history 中的完整率、队列上限、分核 NPU、遥测序号缺口、发送帧/批计数覆盖整次会话，含预热。telemetry_gap_ratio 仅比较首末序号间的去重样本。complete_ratio 仅计算已收到的 Trace。大库会受明细保留策略影响。输出的业务 P99 使用原基准的 NumPy 插值，Dashboard 与 bench report 使用近秩法，不能跨定义直接比较。
- 驱动、内核、DDS、SSH 贡献无法从进程总数直接拆出。建议两机实测比较同负载、同 ROS 域下开关 --ros，配对测量 SSH 与局域网通道，给独立 SSH 进程加 --ssh-pid，另报系统 CPU 及接口 RX/TX 增量。Observer CPU 是含解码的整体进程成本。系统无法提供的 io、wakeups、PSI 与分核占用保留 null。

同一终端计算每组中位数和相对 A 的变化，输出列依次为组、轮数、单核 CPU、峰值 RSS、FPS、FPS 变化百分比、P99 和 P99 变化百分比。

```bash
python3 - "$exp/final/summary.json" "$exp/repeat/summary.json" <<'PY'
import sys,json,statistics
data=[t for f in sys.argv[1:] for t in json.load(open(f))["trials"]]
def med(group,key):
    return statistics.median(t[key] for t in data if t["group"]==group)
for g in sorted(set(t["group"] for t in data)):
    fps=med(g,"received_hz")
    p=med(g,"local_latency_p99")
    print(g,sum(t["group"]==g for t in data),*(round(x,3) for x in (
        med(g,"board_monitor_cpu_pct"),med(g,"peak_rss_mib"),fps,
        100*(fps/med("A","received_hz")-1),p,100*(p/med("A","local_latency_p99")-1))))
PY
robotscope/scripts/run bench report --db "$exp/final/1-D/history.sqlite"
```

## 2. 两台设备与 24 小时运行

先按[每日流程](user_guide.md)启动 PC Server、隧道及板端 Remote。做真实两机对照时固定同一输入回放、任务、域和网络，每轮开新 Server 会话。A 停止所有监控，B/C 分别使用归档版 Local 和手工 Server/Agent 配旧 Observer，D/E/F 用对应档位，G 在 PC 增开录制。隔离试验才使用 Diagnostic。不要在现场人为制造真实机器人失联或中止主业务。长稳验证只跑日常档位。

板端 T2 在 Remote 已稳定后执行，取管理 PID 作为进程树根。按需给 sample 加 `--ssh-pid` 和经过核对的本次隧道服务进程 PID。默认不把其他登录会话计费。提前确认输出空间和 PC 历史保留量。

```bash
cd ~/robot_vision
rt="${RS_RUNTIME:-${XDG_RUNTIME_DIR:-/dev/shm}/robotscope-$(id -u)}"
robotscope/scripts/run status remote
owner="$(python3 -c 'import json,sys; print(json.load(open(sys.argv[1]))["pid"])' "$rt/remote.pid")"
day="$(mktemp -d "$HOME/robotscope-day-XXXXXXXX")"
robotscope/scripts/run bench sample --pid "$owner" --seconds 86400 --interval 5 --out "$day/stats"
python3 -m json.tool "$day/stats/summary.json"
```

可先改为 60 秒试运行。确认检查进程活着、RSS 无持续上升、trace_discarded/queue_dropped 变化、FD/线程是否稳定、断开测试隧道后业务心跳能否继续，重建后应恢复上报并标记缺口。另一个板端终端在开始、中段和结束各做一次低频快照。

```bash
rt="${RS_RUNTIME:-${XDG_RUNTIME_DIR:-/dev/shm}/robotscope-$(id -u)}"
python3 - "$rt/remote.pid" <<'PY'
import json,sys,pathlib
info=json.load(open(sys.argv[1]))
for name,pid in info["children"].items():
    root=pathlib.Path("/proc")/str(pid)
    print(name,pid,"fd",len(list((root/"fd").iterdir())),"threads",len(list((root/"task").iterdir())))
PY
```

PC P1 关闭实时写入后导出本轮统计。关注 planning.execution、control.execution、period_ms、deadline_miss、npu_mean_pct 及丢弃计数。若原数据没有超期字段应显示 null。路径规划与控制还需要同任务无监控的业务侧基线，不能仅以调度抖动推导 Deadline Miss。

```bash
cd ~/robotscope-pc
robotscope/scripts/run bench report --db robotscope/data/edge.sqlite
sqlite3 -readonly robotscope/data/edge.sqlite 'PRAGMA quick_check;'
```

## 3. 回归与旧库等价性

板端 T1 使用上方已构建的版本和同一 exp 目录。只在隔离测试域执行，确保没有其他工作占用同域。CMake 会根据依赖跳过部分可选测试，检查实际通过及跳过数。

```bash
cd ~/robot_vision
source /opt/ros/humble/setup.bash
export ROBOTSCOPE_BIN="$PWD/robotscope/build-edge" SCOPE_BIN="$PWD/robotscope/build-edge"
export ROS_LOCALHOST_ONLY=1 ROS_DOMAIN_ID=216 OPENBLAS_NUM_THREADS=1 OMP_NUM_THREADS=1
ctest --test-dir robotscope/build-edge --output-on-failure
python3 robotscope/tests/overhead_ros.py --seconds 10 --rate 150
python3 robotscope/tests/trace_soak.py --seconds 15
```

历史测试只读已关闭的数据库副本。本工作区包含下列三份私有库，便携源码包不带原始历史。其他环境可将有 spans 的已关闭 V3.1 库副本放到 replays。若存在活动 WAL，先用[备份 API](migration_guide.md)。

```bash
mkdir "$exp/replays"
cp robotscope/data/v3-acceptance-20261213/{motion,vision,vision-long}.sqlite "$exp/replays/"
python3 robotscope/tests/compare_profiles.py "$exp/robotscope" "$exp/replays" > "$exp/old.txt"
python3 robotscope/tests/compare_profiles.py "$PWD/robotscope" "$exp/replays" > "$exp/new.txt"
diff -u "$exp/old.txt" "$exp/new.txt"
```

diff 为空代表去掉新增 integrity 后旧响应逐项一致。另有隔离控制夹具，已有 ROS 包测试构建时运行以下命令。使用本次板上已经安装的节点时，也可按原 CMake 注册相同夹具，避免重建或改动业务代码。

```bash
cd ~/robot_vision
mkdir "$exp/ros-check"
source /opt/ros/humble/setup.bash
source robotscope/build-v31/ros-install/share/autonomous_exploration/local_setup.bash
export ROS_LOCALHOST_ONLY=1 ROS_DOMAIN_ID=216 ROBOTSCOPE_BIN="$PWD/robotscope/build-edge"
printf 'add_test(test_ros_safety "/usr/bin/python3" "%s" "%s" "%s")\n' "$PWD/ros2_ws/src/autonomous_exploration/test/test_ros_safety.py" "$PWD/robotscope/build-v31/ros-install/lib/autonomous_exploration/exploration_node" "$PWD/ros2_ws/src/autonomous_exploration/config/exploration.yaml" > "$exp/ros-check/CTestTestfile.cmake"
python3 robotscope/tests/motion_trace.py --ros-build "$exp/ros-check" --db "$exp/control.sqlite"
robotscope/scripts/run bench report --db "$exp/control.sqlite"
```

验收按相同任务的 A 为基准。Lite 组 CPU 争取低于单核 3%–5%，FPS 下降不超过 3%，主业务 P99 增幅不超过 5%，可证实的新增控制超期为零。单轮、缺测或短窗口不能签署长期达标。
