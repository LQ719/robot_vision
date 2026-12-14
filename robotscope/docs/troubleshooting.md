# 故障定位与恢复

先保留原业务。下文端口和路径沿用[部署指南](deployment_guide.md)。若自定义了 RS_RUNTIME，在各命令前恢复该变量。前台直接启动的 agent/server 不会写受管 PID。

## 第一轮检查

PC 终端 P1 执行。

```bash
cd ~/robotscope-pc
export ROBOTSCOPE_BIN="$PWD/robotscope/build-edge"
rt="${RS_RUNTIME:-${XDG_RUNTIME_DIR:-/dev/shm}/robotscope-$(id -u)}"
robotscope/scripts/run status
tail -n 50 "$rt/server.log"
ss -ltnp | grep -E ':(9410|9411)\b'
curl -fsS http://127.0.0.1:9410/api/status | python3 -m json.tool
curl -fsS http://127.0.0.1:9410/api/devices | python3 -m json.tool
robotscope/scripts/run check --port 9411
```

板端 B1 执行。TCP 直连时将最后一条改为 `robotscope/scripts/run check --host "$PC" --port 9411`，PC 为部署时输入的私网 IPv4。

```bash
cd ~/robot_vision
export ROBOTSCOPE_BIN="$PWD/robotscope/build-edge"
rt="${RS_RUNTIME:-${XDG_RUNTIME_DIR:-/dev/shm}/robotscope-$(id -u)}"
robotscope/scripts/run status
tail -n 50 "$rt/remote.log"
ip -br -4 addr
ss -ltnp | grep ':19411'
robotscope/scripts/run check --port 19411
```

## 连接和进程

|现象|判断和恢复|
|---|---|
|PC 收不到数据|先在 PC 做 Pong，再从板端做。前者失败检查 Receiver、监听地址和端口占用。后者失败检查隧道、路由、白名单和防火墙。直连时 PC 回环探测会失败，改从已授权板端测。两处成功再看 agent.state、seq、samples_sent 及当前会话，有多设备时核对 boot_id|
|SSH 无法登录或建立转发|PC 用下方命令查看板端 SSH 握手。确认账号、密钥、SSH 服务和转发权限。绑定失败先查 19411 的属主，选另一个空闲回环端口并同步换 Agent 参数。不要关闭主机指纹检查|
|Dashboard 无法打开|先 curl 检查 HTTP 响应。9410 是 HTTP，9411 是 RSCP。端口冲突可在 PC 重启服务时加 --port 9413，改用 http://127.0.0.1:9413/ 。确认打开页面的浏览器在 PC 端|
|WSL2 故障|在 WSL 内检查 curl、ip route、SSH，P1、P2 在同一发行版运行。Windows 使用 localhost:9410。NAT 下不要把仅 WSL 可达的 IP 配给板端。若 HTTP 通而 ROS 不通，按下节单独查 DDS、播组与防火墙|
|Agent 意外退出|先读 remote.log。检查板端 Release 架构、配置字段、用户目录权限、重复 Trace 名、Observer 依赖、诊断时限和内存预算。确认原管理进程不在后按部署指南重新 start remote。相同用户重新订阅，新实例从零开始。状态文件可能是旧快照|
|Server 意外退出|检查 server.log、磁盘、SQLite 和端口。确认没有其他写者后，复用原 db 重启 P1。隧道仍在则无需重启板端，选择新会话。已淘汰或未提交数据无法自动恢复|
|网络中断|让 Remote 退避，修复网络，SSH 退出时只重建 P2，再查 Pong、reconnects 和 recovery_ms。长时间离线改用 standalone。没有无界历史补传|
|数据积压|比较 queue_depth、queue_dropped、expired、alert_dropped、trace_discarded、trace_retries 和 PC trace_batches_lost。先停预览与非必要录制，查 PC 磁盘，再降回 Lite。别用无限队列掩盖慢接收|

```bash
read -rp '板端 IPv4 ' BOARD
ip route get "$BOARD"
ssh -v -o ConnectTimeout=5 "cat@$BOARD" 'id; ss -ltn | grep 19411 || true'
```

若 PID 归属核验失败，停止命令将拒绝发送信号。先看 `cat "$rt/remote.pid"` 和 `ps -eo pid,ppid,lstart,args`。不要用 killall、pkill、删除 SQLite 锁或向整个登录进程组发信号。管理器被强行终止时子进程可能残留，需要按已记录的 PID、实际命令、UID、启动时间核对，避免用过期 PID 停错进程。

## DDS、Trace 和图像

在有 ROS 的设备上分别执行以下命令，域和 RMW 按实际业务替换。

```bash
source /opt/ros/humble/setup.bash
export ROS_DOMAIN_ID=20 ROS_LOCALHOST_ONLY=0 RMW_IMPLEMENTATION=rmw_fastrtps_cpp
ros2 topic list -t
ros2 topic info /robot_vision/results --verbose
ros2 topic info /exploration/status --verbose
ros2 topic info /camera/image_raw --verbose
```

- **ROS 2 Topic 无法发现**　核对 DDS 域、localhost 限制、发布者是否存在、消息类型、QoS、allow/deny、essential 和当前降级档。业务和 Observer 都要先 source 环境。等待图周期，Lite 默认最多约 15 秒。改域后可在新的环境重建 ROS CLI daemon。监控不自动调整现场 QoS。
- **Trace 缺失**　板端运行 `robotscope/scripts/run status remote`。检查 trace_bound、trace_frames 和源端 dropped。确认同 UID、同名 ROBOTSCOPE_TRACE、先设置再启动、没有第二个监听者。检查 PC 会话、任务类别、事件时间和采样策略。Standalone 不收 Trace。没有特定探针的算法不会从资源曲线生成阶段。旧历史缺 spans 时只显示可用字段。
- **预览卡顿**　在 PC 验证话题真实到达，核对 sid、instance 和 --preview-root。降级或租约过期会主动暂停。正常时优先低频压缩输入，使用 --hz 1 --width 480，关闭多余窗口。DDS 带宽不足时停预览，必要 Trace 独立传送。
- **CPU 占用过高**　先看 B1 的 level、pressure 和线程扫描。停可选录制、预览、深度诊断，退回 Lite，按 PID 区分 Agent、Observer、SSH、业务和 PC Writer。若必须定位，使用[低频采样](benchmark_guide.md)，不要在过载时自动附加侵入式工具。

## SQLite 异常

在 PC 检查数据库目录的容量、inode、权限和日志。先停录制和 Server，在原目录保留 db、-wal、-shm，再用只读连接检查。不要删除 WAL、执行强制修复或覆盖唯一副本。

```bash
cd ~/robotscope-pc
df -h robotscope/data
df -i robotscope/data
ls -lh robotscope/data/edge.sqlite*
robotscope/scripts/run stop recording
robotscope/scripts/run stop server
sqlite3 -readonly robotscope/data/edge.sqlite 'PRAGMA quick_check;'
```

正常结果为 ok。空间不足先把已关闭且已核验的旧归档转移到有容量的磁盘。校验未通过时保留整套文件供恢复，新采集改用新的 --db 路径。旧库备份和回滚见[迁移指南](migration_guide.md)。
