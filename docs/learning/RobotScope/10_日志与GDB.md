# 10　把日志与线程调用栈放进同一条时间线

ROS 观察器从 /rosout 读取源节点、等级和短消息。每条业务事件有观察器实例及序号，Server 在一个会话里用记录 id 和 ordinal 标识事件。原始记录保留源端时间；事件列表按服务端接收时间过滤。在数据库里先按 session、device、level 缩小范围，再从 id 回到同一份采样。日志随历史会话轮换；巡检程序还保有自身的文件日志。[观察器](../../../robotscope/adapters/ros2/adapter.py) · [事件索引](../../../robotscope/server/history.py) · [巡检日志](../../../vision/patrol_log.py)

```bash
cmake -S robotscope -B robotscope/build-debug -DCMAKE_BUILD_TYPE=RelWithDebInfo
cmake --build robotscope/build-debug -j2
gdb --batch -ex 'break main' -ex run -ex bt --args robotscope/build-debug/scope-test
```

这是 GDB 自己启动的测试进程。断点命中后可用 info threads 和 thread apply all bt 比较线程栈。对于阻塞，间隔取两次栈并比对等待对象。单次看到 futex_wait 只能确认当时在等待。对已有 core，使用同一可执行文件及匹配的共享库，在 GDB 中检查触发信号的线程、bt full 和局部变量。

```bash
robotscope/scripts/run diagnose gdb --safe-stopped --db "$DB" --session "$SID" --device "$DEVICE" --pid "$TEST_PID"
robotscope/scripts/run diagnose core --db "$DB" --session "$SID" --device "$DEVICE" --executable "$EXE" --core "$CORE"
```

attach 期间目标线程可能暂停，只在仿真、独立测试或已安全停机的设备显式运行。可用 `ulimit -c` 和 `cat /proc/sys/kernel/core_pattern` 查询当前系统的 core 策略。归档目录保存 output.txt、manifest.json，可用 --incident 连到故障窗口。失权、工具缺失或超时会保留实际错误。面试时从“哪一条线程在等谁”继续推导，说明还需哪一把锁或哪一帧调用栈的证据。[诊断实现](../../../robotscope/scripts/diagnose.py)
