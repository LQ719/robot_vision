# 01　从 Linux 接口读出一秒钟的资源消耗

在板上同时运行相机解码与推理时，负载可能转移到某一 CPU 核。先看逐核的忙碌比例，再看每核 cpufreq 暴露的当前频率。/proc/stat 给的是自启动累计的调度时间。SystemCollector 保存上次各核的 total 与 idle，只对同名核心的两次读取做差。[系统采集](../../../robotscope/src/collectors/system.cpp) · [差分函数](../../../robotscope/src/core/common.cpp)

1. 前八列求和得到 total，guest 与 guest_nice 已计入 user/nice。再把 idle 与 iowait 相加。这个口径把等待 I/O 的时间计入空闲。
2. 利用率为 100 × (1 − Δidle/Δtotal)。首样本、核重新出现、计数回退或分母为零时输出 null。系统平均的 100% 表示全机忙碌。
3. 内存采用 MemAvailable，字节数从内核的 KiB 乘 1024。statvfs 的 f_bavail 表示普通用户可用空间。磁盘的扇区计数以 512 字节换算，同一设备的整盘和分区需分别解读。
4. 温区按 type 枚举。devfreq 按驱动提供的 name 匹配设备，记录 load、cur_freq 及来源。当前板的 NPU 节点名包含 27700000.npu；迁移时重新枚举。cooling_device 的状态还需要结合设备类型解释。[硬件适配器](../../../robotscope/adapters/rk3576/hardware.cpp)

```bash
head -n 10 /proc/stat
sleep 1
head -n 10 /proc/stat
cat /proc/loadavg /proc/uptime
for z in /sys/class/thermal/thermal_zone*; do cat "$z/type" "$z/temp"; done
```

手算一组相邻计数，再与页面量级比较。两个终端采样时刻不同，允许出现差异。练习关闭一个测试实例，再打开历史会话，找首次 CPU 为 Unavailable 的记录。面试时说明为何进程 CPU 可超过 100%，并说明 load average 还包括哪些等待任务。下一章从 /proc/PID/stat 找出进程的累计时间。
