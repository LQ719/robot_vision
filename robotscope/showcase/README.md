# RobotScope V3.0 历史回放

**[打开在线回放](https://lq719.github.io/robot_vision/#network)** · [下载离线包](https://github.com/LQ719/robot_vision/archive/refs/heads/gh-pages.zip)

用新版桌面浏览器打开链接即可查看。需要断网演示时，解压离线包并双击 `index.html`。所有页面、数据和图片都在同一个文件中。

## 从通信记录追到一帧图像

1. 在「ROS 2 与通信」点「起点」和「播放」，观察话题接收状态。可以暂停、逐点前进或拖动游标。
2. 点顶部「定位最慢帧」，查看第 30 帧的瀑布图和第 13 帧的 P50 参考值。视觉端到端用时从 127.19 ms 增至 231.00 ms，其中排队从 5.28 ms 增至 120.72 ms，模型推理从 55.88 ms 降至 47.83 ms。可优先排查队列和工作线程，根因仍需进一步验证。
3. 在[时延总览](https://lq719.github.io/robot_vision/#latency)缩放趋势、点选其他帧。[探索地图](https://lq719.github.io/robot_vision/#exploration)可查看语义地图和对应照片。[实验对比](https://lq719.github.io/robot_vision/#experiments)可选归档并导出中文报告。

[![通信回放页面](screenshots/network.png)](https://lq719.github.io/robot_vision/#network)

[![同帧追踪瀑布与阶段耗时对比](screenshots/trace.png)](https://lq719.github.io/robot_vision/#latency)

## 公开范围

- 本次只读快照来自 RK3576 视觉测量，包含 10 个遥测采样、50 帧视觉数据、496 个追踪阶段。会话未配置业务时延预算，也未产生故障黑匣子记录。未采集的话题或指标保留原有的缺失提示。
- 地图、11 张物体照片和 7,025 条逐帧检测摘要来自仓库中一份[独立探索任务](../../ros2_ws/exploration_runs/completed-1796965368311312355-2418)。11 组[实验归档](../docs/evidence/lab)各有独立的测量条件。请分别解读这些资料。
- 公开版复用 [Dashboard](../dashboard) 和[服务端统计逻辑](../server/profiler.py)。浏览器在本地读取选定的快照，禁止联网查询，无法连接机器人、采集或控制设备。新采集的数据不会自动发布。
- 构建器以只读模式打开指定数据库，检查会话、设备和记录数，过滤网络地址、主机名、启动标识、命令行、本地用户路径和 ROS 2 日志正文。公开页面中的数据可以被下载。更换归档前须复核公开内容与筛选规则。

## 开发机生成与验证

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

Pages 使用独立的 `gh-pages` 分支根目录。重新构建并核验 `robotscope/build-showcase/index.html` 后，可在临时目录更新该分支，保留 `.nojekyll`。下面命令只提交已检查的单个 HTML 文件。

```bash
work=$(mktemp -d)
git clone --single-branch --branch gh-pages https://github.com/LQ719/robot_vision.git "$work"
cp robotscope/build-showcase/index.html "$work/index.html"
git -C "$work" add -- index.html
git -C "$work" diff --cached --stat
git -C "$work" commit -m "Update reviewed RobotScope history replay"
git -C "$work" push origin gh-pages
```

构建完成后再次运行线上检查。常规源码提交不会改动公开回放。
