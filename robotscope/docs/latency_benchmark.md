# 时延实验室

[实验归档](evidence/lab/) · [浏览器截图](screenshots/lab.png) · [性能开销](performance_optimization.md)

## 采集一组可回放的数据

从仓库根目录开始。依赖项目虚拟环境、ROS 2 Humble、测试图片、ONNX 和 RKNN 模型及对应运行时。程序使用本机隔离域，发布仓库的固定测试图片。在没有其他任务的测试域运行，每次使用新目录。与在生产控制域中运行的机器人隔离。

```bash
source /opt/ros/humble/setup.bash
export ROBOTSCOPE_BIN="$PWD/robotscope/build-v3"
export ROS_LOCALHOST_ONLY=1 ROS_DOMAIN_ID=162
work=$(mktemp -d)
ROBOTSCOPE_TRACE="rs-bench-$$" .venv/bin/python robotscope/scripts/benchmark.py --domain 162 --seconds 10 --backend npu --out "$work/trace"
robotscope/scripts/run history --db "$work/trace/on/history.sqlite" --lab-root robotscope/docs/evidence/lab
```

`summary.json` 保存输入、模型、Agent 的哈希、平台、测量窗口和结果。每次先关监控再开监控，分为 `off` 和 `on` 两组。`measurements.json` 只含测量窗口内结果，数据库还包含热身和收尾。固定输入可用来对比相同模型的检测结果，无法代表动态现场的识别率。

## 生成自己的 A/B 归档

以下实验使用独立进程和新目录。运行前确保目标板没有正在执行的机器人任务，尤其是 CPU 和规划竞争用例。`network` 只对自身本机数据报延后接收。`stop` 是带关联号的一维仿真。实验不会更改主机网络配置或向底盘发送指令。

```bash
source /opt/ros/humble/setup.bash
export ROBOTSCOPE_BIN="$PWD/robotscope/build-v3"
export ROS_LOCALHOST_ONLY=1 ROS_DOMAIN_ID=163
unset ROBOTSCOPE_TRACE ROBOTSCOPE_SCHED_SECONDS
runs=$(mktemp -d)
for backend in cpu npu
do
  .venv/bin/python robotscope/scripts/benchmark.py --backend "$backend" --seconds 6 --domain 163 --out "$runs/$backend"
done
for kind in queue async pressure network planning sampling copy affinity stop backend monitor
do
  robotscope/scripts/run lab "$kind" --out "$runs/lab" --npu-run "$runs/npu" --cpu-run "$runs/cpu"
done
robotscope/scripts/run history --db "$runs/npu/on/history.sqlite" --lab-root "$runs/lab"
```

进入“实验与性能对比 → 实验对比”，根据归档标题选择实验。归档带原始观测、参数、来源、环境与分组统计。不同实验测量边界各异，不能跨行计算优化比例。仅需要一种实验时可单独执行相应的 `run lab`。例如 `queue` 无需模型或 ROS。模型对比需要两次 benchmark 的原始测量，缺失时明确报错。

## 本次实测

下表由本次 11 份归档中各组有效观测按近秩法核对。P95 单位均为 ms。标记“隔离负载”的项目用独立测试任务，结果不代表真实业务。

|用例和测量边界|性质|A / B|有效数 A / B|P95 A / B|
|---|---|---|---:|---:|
|queue 排队到完成|隔离负载|有界 FIFO / 最新帧|82 / 78|70.8044 / 10.1848|
|async 提交到完成|隔离负载|同步 / 单工作线程|120 / 120|0.9019 / 114.3366|
|pressure 任务响应|隔离负载|空载 / 同核竞争|120 / 120|0.3662 / 0.2303|
|network 数据报收发|隔离负载|直接 / 延后接收|120 / 120|0.0203 / 2.4747|
|planning 任务响应|隔离负载|空载 / 同进程网格搜索|120 / 120|0.3690 / 5.2576|
|sampling 采集时间|真实 Agent|常规 / 缩短周期|12 / 23|38.7385 / 27.4188|
|copy 缓冲访问|本机微基准|复制 / 只读视图|120 / 120|0.4295 / 0.0029|
|affinity 单次哈希|本机微基准|继承亲和性 / 绑定单核|120 / 120|0.9054 / 1.3932|
|stop 命令至持续零速|一维仿真|基准 / 对照减速度|120 / 120|760 / 630|
|backend 同图模型调用|实际推理|CPU / NPU|9 / 47|615.04 / 59.01|
|monitor 图像到结果生成|实际 NPU 推理|关闭 / 开启普通监控|47 / 47|170.78 / 175.13|

**解读**。队列试验中，最新帧策略缩短了该负载下的尾部时间，丢帧比例也从 31.67% 增至 35.00%。同步和异步的区别包含任务提交节奏与积压。CPU 竞争组此次 P95 更低，单次结果不能推断负载有益。CPU 与 NPU 使用相同图像和不同执行格式，样本少，且未在此处验证等精度。监控开关的 6 秒与 10 秒结果方向不同，需交替次序、多轮重复、匹配温度和输入速率，再评估是否存在稳定差异。
