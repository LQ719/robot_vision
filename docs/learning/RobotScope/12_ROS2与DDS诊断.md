# 12　观察 ROS 2 图而不打断控制链

原 C++ 节点有控制、I/O、管理、保存回调组；四线程执行器之外还有探索工作线程。其 Trigger 服务是 start、pause、resume、recover、stop、save。独立巡检提供 /vision/stop，并在已发现适用服务端时使用 NavigateToPose。Server 只记录观察器发现的 Topic、Service、Action 和消息类型。[探索节点](../../../ros2_ws/src/autonomous_exploration/src/ros_node.cpp) · [原工程接口](../../../ros2_ws/src/autonomous_exploration/docs/interfaces.md)

| 接口 | 项目实际行为 | RobotScope 的读法 |
|---|---|---|
| /scan、/odom、/imu、/exploration/imu_odom | SensorDataQoS，设备及配置决定哪些存在 | 匹配实际发布者后计算收到的频率、间隔和超时 |
| /clock、/tf、/tf_static | 仿真时钟、动态和静态变换 | 记录时钟回拨、最近变换边；静态发布端支持时请求 transient-local |
| /robot_vision/results、/vision/performance、/exploration/semantic_detections | String JSON，不同视觉入口 | 压缩为性能字段，按来源计算最近 120 个推理样本的 P50/P95/P99 |
| /exploration/status、/vision/status | 探索 YAML、巡检 JSON，可靠并保留最近状态 | 记录状态转换、计划成功/失败、错误、返航误差、停车请求及反馈 |
| /cmd_vel、/sim/cmd_vel_safe | 敏感控制链，巡检会核对订阅者身份 | 只查端点。探索发布程序的成功发送计数供适配器按单调接收间隔估计命令频率 |
| 相机图像、场景图、地图 | 大载荷或仅偶尔更新 | 默认观察发布端和 QoS。通用视觉报告输入回调 FPS、单槽占用、等待、解码、丢弃和阶段时间 |

订阅者采用 best-effort，按实际类型匹配。对静态 TF 和已知状态话题，检查发布端耐久性后选择订阅耐久性。图中 QoS 是端点声明值。应用接收频率还受网络、调度和观察器自身影响。当前 TF 显示最新消息内的父子 frame，逐帧 TF 可达性仍由原工程在对应时间戳查询。[观察器](../../../robotscope/adapters/ros2/adapter.py) · [严格端点检查](../../../vision/patrol_motion.py)

通用视觉的 JPEG 编码及 results.publish 返回耗时附在下一帧，并带 previous_output_sequence。后者度量本地 API 返回；接收端仍需独立计时。巡检 stopped_verified 复用既有停车后的保护输出与里程计核验。C++ 探索的 stop_feedback 表示零速命令后的新鲜里程计观测，阈值为线速 0.025 m/s、角速 0.045 rad/s。没有新鲜反馈时保持等待，持续 1.2 秒后记录核验缺失。部署到真实底盘需要独立物理反馈。面试时区分这两种证据来源。[状态输出](../../../ros2_ws/src/autonomous_exploration/src/ros_output.cpp) · [视觉埋点](../../../vision/live.py)

Explorer::transition 保留最近 32 次状态变化的原节点单调时间、序号和前后状态。适配器按实例代号去重；两次状态广播间发生的短暂 ERROR 也能留下事件。窗口已溢出时记录 transition_gap。旧节点仍可从实际收到的 state 字段推断采样点之间的变化。[状态机源码](../../../ros2_ws/src/autonomous_exploration/src/explorer.cpp)

```bash
source /opt/ros/humble/setup.bash
ctest --test-dir robotscope/build -R ros_loop --output-on-failure
```

该测试在只限本机的独立域发布测试时钟和状态，检查端点、超时和控制话题订阅数。已部署现场可用 ros2 topic info -v 核对监控加入前后的控制链端点。可选 Nav2 服务需由实际运行时发现。
