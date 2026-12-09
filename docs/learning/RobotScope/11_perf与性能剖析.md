# 11　从进程指标下钻到热点

CPU 高且主要在线程 TID 上增长时，可以用 perf stat 检查 task-clock、context-switches 和 page-faults，再用 perf record 按频率采样调用栈。监控线程的正常采集周期中不会运行这些程序。诊断脚本默认 5 秒、限制运行时间和单文件体积，perf record 成功后调用 perf report --stdio 生成文本。[命令构造与归档](../../../robotscope/scripts/diagnose.py)

```bash
uname -r
command -v perf
cat /proc/sys/kernel/perf_event_paranoid
perf list
robotscope/scripts/run diagnose perf-stat --db "$DB" --session "$SID" --device "$DEVICE" --pid "$TEST_PID"
robotscope/scripts/run diagnose perf-record --seconds 10 --db "$DB" --session "$SID" --device "$DEVICE" --pid "$TEST_PID"
```

本轮板端内核为 6.1.99-rk3576，当前用户环境缺少 perf 可执行文件。部署时先核对厂商内核配置、PMU、权限与匹配的用户态工具，用一个短测试进程检验可用事件。火焰图可在独立分析机对已采集的 perf.data 用 perf script 导出，再交给已安装的 FlameGraph 工具。采样率、符号缺失与栈展开方式都会影响结果，不据此推算每次函数的精确耗时。

- 怀疑 I/O 阻塞时用 strace 的限时汇总观察系统调用，再结合线程状态与设备读写计数。pidstat 可独立核对单核 CPU、RSS、I/O 和上下文切换。
- 网卡 RX/TX、错误与丢弃来自本地驱动。iperf3 在明确指定的测试对端测吞吐；tcpdump 只在操作者指定接口限时截取。Wireshark 可用 rtps 显示过滤器复核 DDS 发现和用户数据的时序；自定义 TCP 通道可按 tcp.port == 9411 查看。隧道加密后，在回环端能看到明文协议。
- 内核驱动异常可限时归档 dmesg。具备 ros2_tracing 和 LTTng 的测试机可先执行 ros2 trace --help 核对发行版参数，跟踪 callback_start / callback_end，再按线程与本机时间关联。本机未安装 trace 子命令。

```bash
robotscope/scripts/run diagnose strace --db "$DB" --session "$SID" --device "$DEVICE" --pid "$TEST_PID"
robotscope/scripts/run diagnose tcpdump --db "$DB" --session "$SID" --device "$DEVICE" --interface lo
# 在授权的测试对端先执行 iperf3 -s -1
robotscope/scripts/run diagnose iperf3 --db "$DB" --session "$SID" --device "$DEVICE" --peer "$PEER"
```

面试练习是解释高 CPU 与低吞吐可能同时出现的三条路径，并为每条路径选择一次最小测量。先用应用层的阶段耗时定位范围，再选择具体采样工具。

在已启用用户态追踪的 Humble 测试机，可先执行 `ros2 run tracetools status`，再设置 `ROS_TRACE_DIR` 并显式运行 `ros2 trace`。在采集期间运行测试节点，按命令提示结束，将产生的跟踪目录打包。使用 `robotscope/scripts/run diagnose archive --file "$TRACE_TAR" --db "$DB" --session "$SID" --device "$DEVICE" --incident "$INCIDENT"` 可把包带回集中索引。Wireshark 的已保存抓包也可用同一入口。[Humble ros2_tracing 使用说明](https://github.com/ros2/ros2_tracing/blob/humble/README.md#trace-command)
