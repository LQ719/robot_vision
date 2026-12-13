# 数据准确性审计进度

2026-12-13，`optimization@1fcf564`。执行完一个检查阶段只表示已收集证据。[主报告](../DATA_ACCURACY_AUDIT.md) 和 [审计行](metrics.tsv) 分别给出判断和边界。旧版 [初始表](initial.tsv) 保留首次扫描状态。未复核项目不得凭相邻项或同名字段转为 PASS。

|阶段|执行记录|关联问题及证据|
|---|---|---|
|1　范围和初始清单|已扫描受版本管理的非图像文件、注册表、协议、数据库表与页面。条件控件列为候选|[版本](sources.tsv)、[表达式](sites.tsv)、[运算](patterns.tsv)、[入口](drivers.tsv)、[注册](registry.tsv)、[接口](routes.tsv)、[库表](schema.json)|
|2　采集与物理含义|已查 RK3576 的实际节点、反汇编取值路径、文本与多节点夹具|A01–03、A17，[驱动](driver.json)、[解析](parser.txt)|
|3　RSCP、存储与 API|已核五库键、样本、7 个历史故障窗、7 条握手合并及端点隔离。跨范围离线负例另列|A04、A11、A16、A24，[库](integrity.json)、[API](http.json)、[握手](handshake.json)、[故障覆盖](incidents.tsv)、[空窗](closures.json)|
|4　统计、单位和时钟|已重算时长、分位、加权、分桶、55 窗口、控制间隔和丢帧比。已独立复现离线预算负例|A04–06、A09–10、A18–21，[统计](statistics.tsv)、[加权](weighted.tsv)、[派生值](derived.tsv)、[归档窗口](ranges.tsv)、[主时钟](batch.tsv)、[夹具](fixture.json)|
|5　界面和离线|两轮浏览器检查，另做 503、错范围、过期里程计和重复阶段复现。核实 154 个代表值、60 个卡片读数、[60 项组合或文本值](bindings.tsv)、44 条 SVG 序列的 508 个点和 16 桶|A07–16、A22–24，[遍历](views.tsv)、[代表值](display.tsv)、[曲线](plots.tsv)、[累计分布](histogram.tsv)、[错误](negative.json)、[锁配对](duplicate.json)、[超时](odom.json)|
|6　历史与真机|两轮五阶段，另一次连续推理，历史和文件分任务核验。编译回归期间曾重启，首次板测临时库丢失。第二轮重建独立探针链|A01、A04、A07、A17–22，[原始行](board-raw.tsv)、[跨层](board-chain.tsv)、[第二轮](repetition.json)、[连续](continuous.tsv)、[近邻](neighbors.tsv)、[异常](anomaly.tsv)、[任务与实验](archive.json)|
|7　回归|已串行重跑，24+36+11 及本次浏览器脚本全部退出 0。独立故障结果不随通用测试通过而取消|[逐项结果](tests.txt)、[复现说明](../../audit/README.md)|
|8　反向覆盖和报告|20 页、2,329 个控件、8,419 个表达式位置都有索引。631 个展示项有独立状态，212 个仍为 BLOCKED，见 [逐项复核条件](pending.tsv)。全量正确性验收未通过|[逐页](coverage.tsv)、[DOM](reverse.tsv)、[源码](source-index.tsv)、[条件候选](conditional.tsv)、[汇总](reverse.json)、[问题](issues.tsv)|

## 模块跟踪

|领域|已核或已复现|未结事项|
|---|---|---|
|系统与进程|CPU、内存、盘计数、接口差分和进程格式参见 [近邻](board-check.tsv) 与 [显示](display.tsv)。A01、A02、A03、A07、A08、A17|受控 GPU、计量仪、热插拔、调度明细和全部权限分支|
|ROS 2 和网络|[同机消息](receipt.tsv)、[接收节奏](ros.tsv)，A08、A21、A22|物理双端、同步误差、真实网络和断流恢复|
|视觉、控制、规划与追踪|[逐帧](frames.tsv)、[周期](timing.json)、[重复调用](same-stage.tsv)，[父子段接收时间](arrivals.tsv)，A04–06、A10、A19、A20|底盘实测、绝对截止、失败帧、双核参考|
|地图、探索、训练、巡检、实验|[轨迹](missions.tsv)、[归档](archive.tsv)、[语义统计](semantic.tsv)，A14、A18|独立标注、实体里程和覆盖真值、重复工况|
|历史、事件与故障|[窗口](incidents.tsv)、[回放](browser-public.json)，A09、A11、A15、A16、A24|未公开故障、现场恢复真值及未触发的事件分支|
|配置、录制和导出|[报告](closures.json)、[界面](render.tsv)，A12、A13、A23|实车录制、真实目录授权及缺项处理|

## 历史 13 项复核索引

H01 首整数 A01/A03/A17，H02 分核 A01，H03 覆盖 A02，H04 时间轴与 H05 批次 A04，H06 误差 A05，H07 缩放 A06，H08 黑匣子 A16，H09 打包条件与 H10 代表性 A18，H11 同帧入口 A14，H12 视觉重算与 A10 的控制反例，H13 诊断边界 A10/A16/A19/A21/A22 均已复查。详见主报告第 8 节。

更新时先对该 ID 查 [指标表](metrics.tsv)、同名出现位置和关联问题。记录原始来源、独立计算、实际渲染、版本与复现命令。修改判定必须有新增证据。最后运行 `audit/reverse.py` 检查反查索引，再生成附表并同步正文判定。所有修复建议均待确认。
