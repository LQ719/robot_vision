# 03　Cpp_Python与软件工程

[手册目录](README.md)

## 学习目标

能独立写出可关闭的队列、可重放的库及一个回归测试。

## 前置知识

能编译简单 C++17，能运行 Python。

## 基础概念

所有权、对象生命周期、互斥与数据不变量是不同问题。

## 数学原理

若输入率 $\lambda$ 大于处理率 $\mu$，无界队列在持续过载时约积累 $(\lambda-\mu)t$ 个任务。

## 项目实际源码分析

### 把对象、所有权与异常放回一条调用链

主程序用 `make_shared` 持有 Node，退出回调仅捕获 `weak_ptr`，触发时临时 `lock()`。否则回调可能延长结点生命周期。`unique_ptr<Explorer>` 表示可替换的唯一管理器。`const Grid&` 表示只借读。`search` 的 `parent` 可为空，Dijkstra 仅计算距离时可以省掉父表。ROS 托管消息在回调内按需移动到缓冲，持有对象与借用引用的寿命须分清。[main · main.cpp L3](../../ros2_ws/src/autonomous_exploration/src/main.cpp#L3)、[unique_ptr · ros_node.hpp L91](../../ros2_ws/src/autonomous_exploration/include/autonomous_exploration/ros_node.hpp#L91)、[search · navigation.cpp L15](../../ros2_ws/src/autonomous_exploration/src/navigation.cpp#L15)、[ExplorationNode::ExplorationNode · ros_node.cpp L10](../../ros2_ws/src/autonomous_exploration/src/ros_node.cpp#L10)。

`lock_guard` 的析构能在早返回或异常时释放锁。`unique_lock` 可配合条件变量和非阻塞加锁。`processScan` 的局部守卫退出时复位忙标志，避免某条拒绝路径让扫描永远忙。Python 的 `try/finally` 对应模型释放，临时导出目录在转换成功后再改名。练习 E18 要人为抛异常并验证析构顺序。[ExplorationNode::processScan · ros_scan.cpp L6](../../ros2_ws/src/autonomous_exploration/src/ros_scan.cpp#L6)、[ExplorationNode::controlTick · ros_control.cpp L126](../../ros2_ws/src/autonomous_exploration/src/ros_control.cpp#L126)、[main · model.py L236](../../training/model.py#L236)、[Detector.close · detector.py L227](../../vision/detector.py#L227)。

| 知识点 | 本项目实际用法、取舍 | 独立编程 |
|---|---|---|
| class、RAII、指针与引用 | Grid 有状态，免费函数 `plan(const Grid&,...)` 借读。用对象封装地图边界，调用者不能直接改证据数组。[class Grid · grid.hpp L8](../../ros2_ws/src/autonomous_exploration/include/autonomous_exploration/grid.hpp#L8)、[plan · navigation.cpp L98](../../ros2_ws/src/autonomous_exploration/src/navigation.cpp#L98) | 写 3×3 网格并比较值拷贝、借读及唯一所有权。E18。 |
| vector、stack、queue | DFS 栈以 vector 保存完整帧，可按索引查看父帧和序列化。传感器 FIFO 使用 deque，广度遍历可用 vector 加读下标。`std::stack/queue` 适配器是补充练习。[std::vector<Frame> stack · topology.hpp L58](../../ros2_ws/src/autonomous_exploration/include/autonomous_exploration/topology.hpp#L58)、[ExplorationNode::ExplorationNode · ros_node.cpp L10](../../ros2_ws/src/autonomous_exploration/src/ros_node.cpp#L10)、[frontiers · navigation.cpp L351](../../ros2_ws/src/autonomous_exploration/src/navigation.cpp#L351) | E01、E19 比较 LIFO、FIFO 顺序并验证断连分量。 |
| map、unordered_map | `map<int,TopoPath>` 支持有序遍历，$O(\log n)$ 查找。连续落点按同一格心缓存 A* 路径，散列表平均 $O(1)$，极端冲突可退化。[std::map · topology.hpp L57](../../ros2_ws/src/autonomous_exploration/include/autonomous_exploration/topology.hpp#L57)、[anchor_routes · navigation.cpp L265](../../ros2_ws/src/autonomous_exploration/src/navigation.cpp#L265) | E20 记录重复候选的搜索调用次数。 |
| 优先队列、模板、Lambda | `priority_queue<Work>` 使较小 priority 先弹出。lambda 按目标闭包算启发式。注册 Trigger 的泛型 lambda 用 `auto method` 推断成员函数指针。STL 泛型与手写类模板的范围不同。[search · navigation.cpp L15](../../ros2_ws/src/autonomous_exploration/src/navigation.cpp#L15)、[auto service = · ros_node.cpp L93](../../ros2_ws/src/autonomous_exploration/src/ros_node.cpp#L93) | E02、E21 为相同优先级设计确定性处理并测试严格弱序。 |
| 多线程与锁 | `work` 用条件变量谓词等待就绪/故障/退出，reactor 线程只提交最近扫描。原子标志只保证单个值，不能原子地更新地图和引导。[ExplorationNode::work · ros_control.cpp L240](../../ros2_ws/src/autonomous_exploration/src/ros_control.cpp#L240)、[condition_variable · ros_node.hpp L20](../../ros2_ws/src/autonomous_exploration/include/autonomous_exploration/ros_node.hpp#L20) | E08、E22 实现关闭后唤醒等待者，同时检测过期帧及数据竞争。 |
| NumPy / OpenCV | `pixels` 用维度、stride、端序检查共享的图像缓冲。`rgb_image` 对 BGR/RGB/JPEG 等走不同路径。数组视图仍依赖消息生命周期。[pixels · rosio.py L29](../../vision/rosio.py#L29)、[rgb_image · rosio.py L43](../../vision/rosio.py#L43) | E23 用有行填充的两行红蓝图片找错位和通道颠倒。 |
| 模块化接口 | `Detector.detect` 只接收 RGB uint8 HWC，返回同一套框结构与性能，ROS 和文件入口可替换。[Detector.detect · detector.py L170](../../vision/detector.py#L170)、[one · __main__.py L16](../../vision/__main__.py#L16) | E14 以一张磁盘图替换相机输入，写契约断言。 |
| CMake、库与链接 | `add_library(exploration_core ...)` 不写 STATIC/SHARED，由 `BUILD_SHARED_LIBS` 决定。本机有 `libexploration_core.a`。`exploration_node` 链接核心和 ROS。静态链接时对象被链接到目标，动态库运行时加载并要求 ABI 一致。[add_library(exploration_core · CMakeLists.txt L16](../../ros2_ws/src/autonomous_exploration/CMakeLists.txt#L16)、[target_link_libraries(exploration_node · CMakeLists.txt L25](../../ros2_ws/src/autonomous_exploration/CMakeLists.txt#L25) | E24 构建一个核心库和两个调用方，分别检查 `file` 与 `ldd`。 |
| 单元、集成、版本控制 | 核心测试构造小网格，ROS 安全测试另起节点，几何回放和真实板端实验各答不同问题。先用 `git show` 确认改动，再选择对应回归。[test_core.cpp L1](../../ros2_ws/src/autonomous_exploration/test/test_core.cpp#L1)、[test_ros_safety.py L1](../../ros2_ws/src/autonomous_exploration/test/test_ros_safety.py#L1)、[room_replay.cpp L1](../../ros2_ws/src/autonomous_exploration/test/room_replay.cpp#L1) | E16 从故障提出失败断言。比较历史文件时用 `git show 哈希:路径`。 |

锁顺序分析可从 `work` 出发画边，发现它先取出扫描再释放传感器锁，之后操作地图。若反向调用持有传感器锁等待管理器，可能形成环。把两个锁都改成 atomic 会失去跨字段一致性。用离线小队列测试“无输入关闭、生产过快、消费者抛错”，再在独立构建中用 ThreadSanitizer 查数据竞争。[ExplorationNode::work · ros_control.cpp L240](../../ros2_ws/src/autonomous_exploration/src/ros_control.cpp#L240)、[ExplorationNode::quiesce · ros_node.cpp L126](../../ros2_ws/src/autonomous_exploration/src/ros_node.cpp#L126)。

## 设计原因

安全决策需要有界等待，资料导出允许较高延迟。

## 算法优缺点

换帧能降低过期帧延迟，代价是主动丢帧，不能承诺完整录像。

## 常见故障

锁跨越等待或推理，退出时线程仍使用已释放对象。

## 调试与验证方法

给每个共享字段标记写者、读者、锁、退出路径。

## 独立实践任务

完成练习 E08、E18–E24，以线程能在超时内退出判为通过。

## 知识掌握检查清单

- [ ] 能说明 weak_ptr 的使用场景
- [ ] 能构造 spurious wakeup 不致误取数据的循环

## 推荐参考资料

[main · main.cpp L3](../../ros2_ws/src/autonomous_exploration/src/main.cpp#L3)、[Latest · rosio.py L77](../../vision/rosio.py#L77)、[C++ Core Guidelines 的资源管理和并发条款](https://isocpp.github.io/CppCoreGuidelines/CppCoreGuidelines)。
