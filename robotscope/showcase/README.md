# RobotScope V3.1 历史回放

本轮只生成本地文件，线上地址仍指向此前版本。旧线上快照中的 NPU 调频百分比不能用于性能判断。新旧归档使用各自的真实测量，下面的第 13、30 帧讲解专用于旧片段。

## 新实测片段

从仓库根目录运行以下命令，或双击已生成的单文件。原始数据库仅在验收机的忽略目录中。更换数据需要独立核对内容、来源、哈希、阶段数、任务边界、脱敏与浏览器结果，再更新 [reviewed.json](reviewed.json)。

```bash
python3 robotscope/showcase/build.py --db robotscope/data/v3.1-private/vision.sqlite --out robotscope/build-showcase-v31/index.html
python3 robotscope/showcase/check.py "file://$PWD/robotscope/build-showcase-v31/index.html" --db robotscope/data/v3.1-private/vision.sqlite
```

这份短片段含 11 个遥测样本、58 帧视觉推理和 576 个阶段。点击「定位最慢帧」可比较第 51 帧和第 20 帧。根段内直接子阶段未覆盖时间从 1.78 ms 增至 77.36 ms，需补充埋点及调度证据。详情见[验收报告](../docs/DATA_ACCURACY_REMEDIATION.md)。

## 已有线上入口

**[打开在线回放](https://lq719.github.io/robot_vision/#network)** · [下载离线包](https://github.com/LQ719/robot_vision/archive/refs/heads/gh-pages.zip)

用新版桌面浏览器打开链接即可查看。需要断网演示时，解压离线包并双击 `index.html`。所有页面、数据和图片都在同一个文件中。

## 从通信记录追到一帧图像

1. 在「ROS 2 与通信」点「起点」和「播放」，观察话题接收状态。可以暂停、逐点前进或拖动游标。
2. 点顶部「定位最慢帧」，查看第 30 帧的瀑布图和第 13 帧的 P50 参考值。视觉端到端用时从 127.19 ms 增至 231.00 ms，其中排队从 5.28 ms 增至 120.72 ms，模型推理从 55.88 ms 降至 47.83 ms。可优先排查队列和工作线程，根因仍需进一步验证。
3. 在[时延总览](https://lq719.github.io/robot_vision/#latency)缩放趋势、点选其他帧。[探索地图](https://lq719.github.io/robot_vision/#exploration)可查看语义地图和对应照片。[实验对比](https://lq719.github.io/robot_vision/#experiments)可选归档并导出中文报告。

[![通信回放页面](screenshots/network.png)](https://lq719.github.io/robot_vision/#network)

[![同帧追踪瀑布与阶段耗时对比](screenshots/trace.png)](https://lq719.github.io/robot_vision/#latency)

## 旧片段公开范围

- 本次只读快照来自 RK3576 视觉测量，包含 10 个遥测采样、50 帧视觉数据、496 个追踪阶段。会话未配置业务时延预算。公开包未提供故障黑匣子，无法据此判断运行中有无故障。未采集的话题或指标保留原有的缺失提示。
- 地图、11 张物体照片和 7,025 条逐帧检测摘要来自仓库中一份[独立探索任务](../../ros2_ws/exploration_runs/completed-1796965368311312355-2418)。11 组[实验归档](../docs/evidence/lab)各有独立的测量条件。请分别解读这些资料。
- 公开版复用 [Dashboard](../dashboard) 和[服务端统计逻辑](../server/profiler.py)。浏览器在本地读取选定的快照，禁止联网查询，无法连接机器人、采集或控制设备。新采集的数据不会自动发布。
- 构建器以只读模式打开指定数据库，检查会话、设备和记录数，过滤网络地址、主机名、启动标识、命令行、本地用户路径和 ROS 2 日志正文。公开页面中的数据可以被下载。更换归档前须复核公开内容与筛选规则。

## 旧片段的构建与验证

在仓库根目录执行。构建需要本次验收的原始数据库，路径见下方命令。原库保留在开发机上。构建使用 Pillow 和 PyYAML 读取地图与照片，浏览器回归测试使用 Python Playwright 和 Chromium。下面的安装命令在 Python 虚拟环境中执行。

```bash
python3 -m pip install Pillow PyYAML playwright
python3 -m playwright install chromium
python3 robotscope/showcase/build.py
python3 robotscope/showcase/check.py --db robotscope/data/v3-acceptance-20261213/vision.sqlite
```

测试会检查播放、暂停、单步、逐帧追踪、统计、地图、照片、报告导出、手机宽度和浏览器请求。带 `--db` 时，额外逐窗核对浏览器与本机服务的视觉及 ROS 2 查询结果。仅检查已上线的网页时无需原库。

```bash
python3 robotscope/showcase/check.py 'https://lq719.github.io/robot_vision/#network'
```

## 更新 GitHub Pages

Pages 使用独立的 `gh-pages` 分支根目录。选择并核验目标归档后，可在临时目录更新该分支，保留 `.nojekyll`。下面命令只提交已检查的单个 HTML 文件。

```bash
work=$(mktemp -d)
git clone --single-branch --branch gh-pages https://github.com/LQ719/robot_vision.git "$work"
cp robotscope/build-showcase-v31/index.html "$work/index.html"
git -C "$work" add -- index.html
git -C "$work" diff --cached --stat
git -C "$work" commit -m "Update reviewed RobotScope history replay"
git -C "$work" push origin gh-pages
```

构建完成后再次运行线上检查。常规源码提交不会改动公开回放。
