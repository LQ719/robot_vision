# 源码中文注释

[返回学习手册](../README.md)

想知道小车怎样边走边识别，可以开两个编辑器标签。一个停在相机的 `run`，跟着一帧图像走到检测框。另一个停在 `Explorer::tick`，跟着一次扫描走到下一条速度请求。

| 想回答的问题 | 在 IDE 中按顺序打开 |
|---|---|
| 启动命令带起了哪些进程？ | [默认 launch](../../../ros2_ws/src/autonomous_exploration/launch/exploration.launch.py#L17) → [C++ 入口](../../../ros2_ws/src/autonomous_exploration/src/main.cpp#L3) → [启动服务](../../../ros2_ws/src/autonomous_exploration/src/ros_control.cpp#L320) |
| 一束激光怎样变成地图上的墙？ | [IMU 与轮位移](../../../ros2_ws/src/autonomous_exploration/scripts/imu_odometry.py#L114) → [按采样时间投影光束](../../../ros2_ws/src/autonomous_exploration/src/ros_scan.cpp#L6) → [给栅格投票](../../../ros2_ws/src/autonomous_exploration/src/grid.cpp#L272) |
| DFS 如何处理走不通的父节点？ | [状态机入口](../../../ros2_ws/src/autonomous_exploration/src/explorer.cpp#L1029) → [回溯父节点](../../../ros2_ws/src/autonomous_exploration/src/explorer.cpp#L484) → [容差内求路](../../../ros2_ws/src/autonomous_exploration/src/navigation.cpp#L157) → [确认到达](../../../ros2_ws/src/autonomous_exploration/src/explorer.cpp#L615) |
| 路径找到后为什么还会停车？ | [路径前视点](../../../ros2_ws/src/autonomous_exploration/src/navigation.cpp#L544) → [制动距离](../../../ros2_ws/src/autonomous_exploration/src/navigation.cpp#L582) → [速度发布周期](../../../ros2_ws/src/autonomous_exploration/src/ros_control.cpp#L126) |
| 一帧图怎样变成独立物体？ | [异步收图与推理](../../../ros2_ws/src/autonomous_exploration/scripts/semantic_camera.py#L381) → [检测器输入输出](../../../vision/detector.py#L170) → [按类融合轨迹](../../../vision/semantic_fusion.py#L204) → [地图汇总](../../../ros2_ws/src/autonomous_exploration/scripts/semantic_map.py#L78) |
| 模型怎样从训练数据到板端？ | [按采集组拆分](../../../training/dataset.py#L117) → [导出检测头](../../../training/model.py#L23) → [转换 RKNN](../../../training/model.py#L103) → [核对部署清单](../../../vision/patrol_model.py#L35) |
| 怎样验证现场问题？ | [冻结地图重放制动](../../../ros2_ws/src/autonomous_exploration/test/replay_braking.cpp#L29) → [验证回溯栈](../../../ros2_ws/src/autonomous_exploration/test/test_saved_stack.cpp#L44) → [独立位置评价](../../../ros2_ws/src/autonomous_exploration/test/evaluate_semantics.py#L97) |

## 五类模型的发布源码

发布清单校验三个脚本的完整字节。下表中的阅读副本在相同程序语句旁加入了中文注释，模型运行仍使用发布清单中的文件。部署目录里的长文件名解码器与原始 detector.py 的 SHA256 相同，共用一份阅读副本。[原始 SHA256 清单](../../../gazebo-yolov8n-int8-gv4BtPdb/SHA256SUMS)、[部署时校验的解码器](../../../models/indoor-rk3576/release_decoder_6f60caf503088107ac14c48c01820f8c55a65c34772240bf610948f9814fa0c0.py)。

| 阅读副本 | 从这里追什么 |
|---|---|
| [board_live.py](发布包/board_live.py#L33) | 图像曝光戳、里程计与板端 NPU 推理。 |
| [detector.py](发布包/detector.py#L34) | 三尺度的四边分布怎样解码，补边坐标怎样还原。 |
| [predict.py](发布包/predict.py#L21) | 同图经过不同后端时，输入布局和资源释放如何对应。 |

## 仿真电脑端

配套工程位于独立仓库。可在 IDE 打开 [PC 端逐行注释补丁](pc-simulation-zh.patch)，每段以文件路径和上下文定位，新增行给出中文解释。下面的链接可对照本手册核查的 `4b06a38a` 原始提交。

| 接口 | 原始文件 |
|---|---|
| 启动世界、车体和保护节点 | [simulation.launch.py](https://github.com/LQ719/rk3576_robot/blob/4b06a38a65e852adbc3f14bef1575fbf8b58e7e5/simulation_ws/src/robot_bringup/launch/simulation.launch.py#L22) |
| 车体惯量、光学系与传感器采样 | [robot.urdf.xacro](https://github.com/LQ719/rk3576_robot/blob/4b06a38a65e852adbc3f14bef1575fbf8b58e7e5/simulation_ws/src/robot_description/urdf/robot.urdf.xacro#L31)、[gazebo.xacro](https://github.com/LQ719/rk3576_robot/blob/4b06a38a65e852adbc3f14bef1575fbf8b58e7e5/simulation_ws/src/robot_description/urdf/gazebo.xacro#L21) |
| ROS 与 Gazebo 间消息的方向及可靠性 | [bridge.yaml](https://github.com/LQ719/rk3576_robot/blob/4b06a38a65e852adbc3f14bef1575fbf8b58e7e5/simulation_ws/src/robot_gazebo/config/bridge.yaml#L54)、[bridge_qos.yaml](https://github.com/LQ719/rk3576_robot/blob/4b06a38a65e852adbc3f14bef1575fbf8b58e7e5/simulation_ws/src/robot_gazebo/config/bridge_qos.yaml#L22) |
| 速度请求与保护后输出 | [control_guard.cpp](https://github.com/LQ719/rk3576_robot/blob/4b06a38a65e852adbc3f14bef1575fbf8b58e7e5/simulation_ws/src/robot_sim_control/src/control_guard.cpp#L36) |

教材中的独立程序也有行内注释。可以先做 [练习题](../16_独立编程与实验练习.md)，再打开 [可运行的参考答案](../17_练习参考答案.md)。
