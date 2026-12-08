# 08　DFS自主探索与A星路径规划

[手册目录](README.md)

## 学习目标

手算动态 DFS 和八邻域 A*，在未知区域中维护物理到达的不变量。

## 前置知识

地图与队列，理解第 06、07 章。

## 基础概念

图节点、空间栅格和机器人实际位姿是三种不同索引。

## 数学原理

$f(n)=g(n)+h(n)$，$g$ 为累计代价，$h$ 为到目标剩余总代价的下界。

## 项目实际源码分析

### DFS 的栈为什么要和车一起走

图的节点是实际测量过的观察位姿，树边表示第一次到达的父子关系，拓扑边还可能接到已有节点。`TopoNode` 保存 parent、pose、feature、paths、visited 和 complete。`TopoPath` 有 from/to、入口、轨迹、尝试及状态，`Frame` 保存来边。A* 用地图格表示局部搜索状态，DFS 用拓扑节点 ID 记录任务进度。[struct TopoNode · topology.hpp L9](../../ros2_ws/src/autonomous_exploration/include/autonomous_exploration/topology.hpp#L9)、[struct TopoPath · topology.hpp L17](../../ros2_ws/src/autonomous_exploration/include/autonomous_exploration/topology.hpp#L17)、[Topology::createNode · topology.cpp L24](../../ros2_ws/src/autonomous_exploration/src/topology.cpp#L24)。

1. `findObservation` 从可达安全位置评价净空、能见度、距离、入口与信息收益。`detectEntrances` 对角度排序，按量程和突变成段，验证宽度及地图通行。只在能看到的地方提议入口。遮挡背后须移动后再观测。[findObservation · perception.cpp L229](../../ros2_ws/src/autonomous_exploration/src/perception.cpp#L229)、[detectEntrances · perception.cpp L102](../../ros2_ws/src/autonomous_exploration/src/perception.cpp#L102)。
2. `addPath` 比方向、中心、宽比与视线，反向重访用已有轨迹末端的切向。特征匹配在位置门限和连续可达性后比较 16 个方向的量程、开口位、空闲位。少于八个共同有效量程返回无穷。代码的综合距离为 $0.60d_r+0.25d_o+0.15d_f$。分布相似的平行走廊仍可能混淆。[Topology::addPath · topology.cpp L54](../../ros2_ws/src/autonomous_exploration/src/topology.cpp#L54)、[signatureDifference · perception.cpp L46](../../ros2_ws/src/autonomous_exploration/src/perception.cpp#L46)、[Topology::match · topology.cpp L30](../../ros2_ws/src/autonomous_exploration/src/topology.cpp#L30)。
3. `selectPath` 挑尚未探索或已到重试时刻的 BLOCKED 边，比较 `wrap(entrance.angle)` 最大者。这是一种固定包角顺序，实际代码未以当前 yaw 计算最小转弯。若目标已安全可见且收益不足，标为 OBSERVED。发起后为 EXPLORING，到过的边可以 EXPLORED。受阻、尝试耗尽分别留历史和原因。[Explorer::selectPath · explorer.cpp L752](../../ros2_ws/src/autonomous_exploration/src/explorer.cpp#L752)、[pathStateName · topology.cpp L6](../../ros2_ws/src/autonomous_exploration/src/topology.cpp#L6)。
4. 已有节点经 `matchNode` 处理，已在栈或已完成的回环按实际路径返回。有新待探索工作才允许重开。子节点无分支，`backtrack` 选栈中父节点，先规划并行驶。`motionTick` 要求对原目标满足容差及完整足迹，确认 `reached` 后才改变栈。规划失败、行驶一半、从视点能看见父节点都不足以弹栈。[Explorer::matchNode · explorer.cpp L812](../../ros2_ws/src/autonomous_exploration/src/explorer.cpp#L812)、[Explorer::backtrack · explorer.cpp L484](../../ros2_ws/src/autonomous_exploration/src/explorer.cpp#L484)、[Explorer::motionTick · explorer.cpp L512](../../ros2_ws/src/autonomous_exploration/src/explorer.cpp#L512)、[Explorer::reached · explorer.cpp L615](../../ros2_ws/src/autonomous_exploration/src/explorer.cpp#L615)。

```text
# 栈的相邻两项记录这一次探索中进入子节点的来路。
栈 [A]；观察到分支 AB、AC
实际到达 B → [A,B]；B 发现 D；实际到达 D → [A,B,D]
# 回溯受阻时仍由原节点拥有这条分支，下一次重试使用同一父目标。
D 无分支 → 以 B 的历史位姿规划；受阻则仍为 [A,B,D]
到 B 且验证成功 → [A,B]；遇到已在栈的 A，按环路逻辑回接
回根、确认前沿、必要时补查，再返回原启动位姿
```

静态已知图 DFS 用邻接表需 $O(V+E)$ 时间、$O(V)$ 访问与栈空间。真实任务有重复扫描、匹配、栅格扩展、重规划与实际行程，不能用这个界限预估任务耗时。可独立比较固定角顺序、按转角和按增益排序，报告覆盖率、返航、重复里程和未决边的变化。[Explorer::tick · explorer.cpp L1029](../../ros2_ws/src/autonomous_exploration/src/explorer.cpp#L1029)、[Explorer::checkFrontiers · explorer.cpp L918](../../ros2_ws/src/autonomous_exploration/src/explorer.cpp#L918)。

### Frontier 的几何含义及终止条件

`frontiers` 标记未知连通区域，要求面积足够，从相邻自由边界聚簇，在已知连通空间寻找可以看向边界的视点。先粗采样，必要时逐格并扩展视距。被几何证明狭小且从连通视点不可见的口袋有专门分类。有观测收益却走不到的前沿仍可能导致 INCOMPLETE。`checkFrontiers` 还考虑视点冷却、已尝试方向、失败、角度和距离。近似评分结构为
$$
S=w_g\log(1+G)-w_d C-w_t|\Delta\psi|/\pi-w_f n_f+b_{\rm clearance}.
$$
只以新扫描增加确认计数，默认三次。补查后回家再查边界。未清分支、剩余未决前沿、地图裁剪等写入终态理由。完成不等于房间真值已全部可见。[frontiers · navigation.cpp L351](../../ros2_ws/src/autonomous_exploration/src/navigation.cpp#L351)、[Explorer::checkFrontiers · explorer.cpp L918](../../ros2_ws/src/autonomous_exploration/src/explorer.cpp#L918)、[Explorer::nextVisualStation · visual_survey.cpp L121](../../ros2_ws/src/autonomous_exploration/src/visual_survey.cpp#L121)、[Explorer::finishHome · explorer.cpp L602](../../ros2_ws/src/autonomous_exploration/src/explorer.cpp#L602)。

以离线覆盖率为例，取独立参考图的可达自由格数为分母，分子为其中被估计为自由的格。雷达可见格另有分母，可见但车身不可达的狭缝能造成两个指标不同。西侧实验分别为 $27657/27662$ 和 $36439/37132$。改变分母、地图配准或脚印大小都会改变比例。[reachable_centers · evaluate_map.py L53](../../ros2_ws/src/autonomous_exploration/test/evaluate_map.py#L53)、[observable_free · evaluate_map.py L99](../../ros2_ws/src/autonomous_exploration/test/evaluate_map.py#L99)、[27,657 · dfs-validation.md L15](../../ros2_ws/src/autonomous_exploration/docs/dfs-validation.md#L15)。

### 从 Dijkstra 推到 A*

每个安全格是一个顶点，两格能否相连由 `Grid::step` 判定。直走成本 $r$，斜走 $\sqrt2r$。两侧正交格有任一不安全就不能走对角。Dijkstra 令 $h=0$ 按已知最小代价取出。A* 使用到目标的欧氏距离乘分辨率。寻路时进入低舒适度安全格的步长乘 1.8。`travelCosts` 无目标，不带这个软惩罚，因此距离场和最终 A* 优化的代价可不同。每条边至少是几何步长，由三角不等式 $h(n)\le c(n,n')+h(n')$，启发式一致。若学习代价把低成本降到几何步长以下，应重证下界。[search · navigation.cpp L15](../../ros2_ws/src/autonomous_exploration/src/navigation.cpp#L15)、[travelCosts · navigation.cpp L91](../../ros2_ws/src/autonomous_exploration/src/navigation.cpp#L91)、[Grid::step · grid.cpp L208](../../ros2_ws/src/autonomous_exploration/src/grid.cpp#L208)、[Grid::comfortable · grid.cpp L108](../../ros2_ws/src/autonomous_exploration/src/grid.cpp#L108)。

```text
# 同一次搜索分别保留排队优先级、已走代价和父节点。
dist[start] = 0，堆存 (priority=h(start), cost=0, start)
取最小 priority；若 cost > dist[id]，这是旧项，跳过
若到达目标，结束；逐一查看 8 邻格，通过 step 才计算代价
若新代价改善 dist[next]，记 parent[next]=id，以新 g+h 再入堆
# parent 对应从终点往回走的前驱，实际车辆跟踪的是正序路线。
从目标沿 parent 到起点，反转；逐段验证后尝试有界直连简化
```

这里的 Open List 是优先队列，最短距离数组和旧项检查完成去重，没有另建永久布尔 Closed List。假设每格 1 m 且沿途全舒适，从 $(0,0)$ 到 $(2,1)$，邻居 $(1,1)$ 的 $g=\sqrt2,h=1,f=2.414$。$(1,0)$ 的 $g=1,h=\sqrt2,f=2.414$。若 $(1,0)$ 被占据，第一步对角也失效。真实默认 0.05 m，安全性取决于整个膨胀核，不能直接套单格点机器人例题。搜索在八邻域需约 $O(G\log G)$ 时间及 $O(G)$ 距离/父格空间，重复入堆可按边数计。[search · navigation.cpp L15](../../ros2_ws/src/autonomous_exploration/src/navigation.cpp#L15)、[plan · navigation.cpp L98](../../ros2_ws/src/autonomous_exploration/src/navigation.cpp#L98)。

### 从格心到真实车体

- `clearFootprint` 检实际连续位置，`clearSegment` 检线段扫掠圆盘与完整障碍/未知方格是否相交。`safe` 通过覆盖计数检格心。直连简化还要求舒适度和 `shortcut_length`，保留窄道稠密航点。保守外接圆会拒绝一些矩形车能以特定姿态驶过的通道。[Grid::clearFootprint · grid.cpp L115](../../ros2_ws/src/autonomous_exploration/src/grid.cpp#L115)、[Grid::clearSegment · grid.cpp L133](../../ros2_ws/src/autonomous_exploration/src/grid.cpp#L133)、[comfortableLine · navigation.cpp L56](../../ros2_ws/src/autonomous_exploration/src/navigation.cpp#L56)、[plan · navigation.cpp L98](../../ros2_ws/src/autonomous_exploration/src/navigation.cpp#L98)。
- 目标原点无路，`planWithinTolerance` 排序测试原容差内的安全格心，仍失败再采样连续点并搜索可达锚点，按目标与障碍共同余量排序，复用锚点路径。start 本身不安全会提前退出。有限采样失败不能证明连续空间数学上无解。[startAnchor · navigation.cpp L72](../../ros2_ws/src/autonomous_exploration/src/navigation.cpp#L72)、[planWithinTolerance · navigation.cpp L157](../../ros2_ws/src/autonomous_exploration/src/navigation.cpp#L157)。
- 设原目标容差 0.10 m，替代点离原目标 0.095 m，则保守跟踪余量仅 0.005 m。最终仍查实际位姿相对原目标。可另到安全新视点重观测，地图更新会使上一周期可行的路线失效。[planReobservation · navigation.cpp L296](../../ros2_ws/src/autonomous_exploration/src/navigation.cpp#L296)、[Explorer::motionTick · explorer.cpp L512](../../ros2_ws/src/autonomous_exploration/src/explorer.cpp#L512)、[0.0950693 · failure-analysis-20261204.md L15](../../ros2_ws/src/autonomous_exploration/docs/failure-analysis-20261204.md#L15)。

```mermaid
flowchart TD
 D["DFS / 前沿 / 返航目标"] --> P["检查实际起点与目标"]
 P --> L{"舒适直连成立？"}
 L -->|是| C["连续扫掠与前视跟踪"]
 L -->|否| A["A*、parent 回溯、有界简化"]
 A --> C
 A -->|"失败且允许替代"| T["原容差内格心、连续点、重观测"]
 T --> C
 T -->|"用尽可行尝试"| E["停车、保留栈和原因"]
 C --> M{"实测达到原目标？"}
 M -->|是| U["确认边或弹栈"]
 M -->|"地图或制动条件变化"| P
```

优化的候选包括栅格距离变换减少重复净空查询、D* Lite 增量重规划、以 $(x,y,\theta)$ 和有向足迹规划窄道。前两项须测更新地图带来的失效开销，后一项增大搜索空间，且必须重新证明连续扫掠。以窄缝、拐角、目标容差、历史 N16 地图与不同起点做成组消融。保留同一足迹与终止规则。

## 设计原因

拓扑栈记录探索欠账，几何规划器证明从当前位置是否有路可走。

## 算法优缺点

可解释、可恢复，视点采样和离散地图限制完整性，代价随分辨率上升。

## 常见故障

栈提前弹出、不安全切角、候选格心遗漏、无收益前沿反复派发。

## 调试与验证方法

以冻结地图固定起点、目标、足迹，对照格心、连续落点、实测到达。

## 独立实践任务

完成 E01–E03 和 E16，手绘一个带环路和死胡同的房间。

## 知识掌握检查清单

- [ ] 能手推一次错误弹栈
- [ ] 能证明当前启发式的下界条件
- [ ] 能解释覆盖率分母

## 推荐参考资料

[search · navigation.cpp L15](../../ros2_ws/src/autonomous_exploration/src/navigation.cpp#L15)、[Explorer::reached · explorer.cpp L615](../../ros2_ws/src/autonomous_exploration/src/explorer.cpp#L615)、[LaValle《Planning Algorithms》](https://lavalle.pl/planning/)。
