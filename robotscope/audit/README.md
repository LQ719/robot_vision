# 数据审计复现

审计报告见 [DATA_ACCURACY_AUDIT.md](../docs/DATA_ACCURACY_AUDIT.md)，持续清单见 [TASKS.md](../docs/audit/TASKS.md)。适用于本次仓库、本地五份静止库、独立任务目录和已审核的 gh-pages 快照。未将测试库、原图、网络身份或日志写入报告。原始文件不随审计发布。

## 查看已保存结果

从仓库根目录运行。仅复核已保存结果时不启动 ROS 或 Agent。脚本会更新同名衍生表。如要保留多轮证据，先把 `robotscope/docs/audit` 和主报告保存在自己的私有工作目录中。原始数据库有正在写入的 WAL 时请改用已封存的独立一致副本。不要删除 WAL 或改写在用数据库。

```bash
cd robotscope
export PYTHONDONTWRITEBYTECODE=1
python3 audit/reverse.py
python3 audit/verify.py
```

`reverse.py` 复核原库与受审源码的摘要、逐位置反向映射及证据一致性。安装新的数据库或切换版本后必须分开维护基线，不应把摘要失败直接改为通过。统计为本次版本与归档限定，换数据集时应重审明确写出的帧号、设备、字段和页面位置。

## 从原始数据重跑

以下片段沿用同一个 Bash 会话，在仓库根目录另开终端。需要 ROS 2 Humble、CMake、G++、PyYAML、Python Playwright、Chromium、Node.js、Acorn 或项目已有的 Prettier。板端另需项目的 RKNN 环境。Node 路径应指向本机可用的 Node，实测版本 24。本机已有依赖目录沿用 [原测试手册](../docs/v3_tests.md)。建议顺序执行编译和浏览器，避免低内存设备同时执行重型任务。

```bash
source /opt/ros/humble/setup.bash
export ROS_LOCALHOST_ONLY=1 ROS_DOMAIN_ID=185 PYTHONDONTWRITEBYTECODE=1
export AU="$(mktemp -d)"
export CMAKE_PREFIX_PATH="$PWD/robotscope/build-tools/packages/prefix/usr:$CMAKE_PREFIX_PATH"
export PYTHONPATH="$PWD/robotscope/build-browser/pkg:$PYTHONPATH"
export PLAYWRIGHT_BROWSERS_PATH="$PWD/robotscope/build-browser/cache"
export LD_LIBRARY_PATH="$PWD/robotscope/build-tools/packages/prefix/usr/lib/aarch64-linux-gnu:$LD_LIBRARY_PATH"
export PATH="$PWD/robotscope/build-tools/format/bin:$PATH"
export ROBOTSCOPE_BIN="$AU/build" SCOPE_BIN="$AU/build"
cmake -S robotscope -B "$AU/build" -DCMAKE_BUILD_TYPE=Release
cmake --build "$AU/build" -j1
cmake -S ros2_ws/src/autonomous_exploration -B "$AU/ros" -DCMAKE_BUILD_TYPE=Release -DCMAKE_INSTALL_PREFIX="$AU/install" -DPython3_EXECUTABLE=/usr/bin/python3
cmake --build "$AU/ros" -j1
cmake --install "$AU/ros"
cd robotscope
git show gh-pages:index.html > "$AU/branch.html"
curl --http1.1 -fsSL --retry 2 --max-time 140 'https://lq719.github.io/robot_vision/?audit=1fcf564' -o "$AU/new.html"
cmp "$AU/branch.html" "$AU/new.html"
node audit/sites.mjs
python3 audit/scan.py
```

本次公开文件的 SHA-256 和时间范围在报告第 7 节。若远端更新应明确区分两个版本。在仅有 `branch.html` 时，可重跑本地显示测试，不能宣称已核对当前公网。`sites.mjs` 扫描 JS 表达式，不判断语义。`scan.py` 读取版本管理清单、路由、表结构及指标定义。`initial.tsv` 是验证前的基线，不能用作最后状态。

### 只读采集、统计与浏览器

```bash
c++ -std=c++17 -Iinclude -isystem build-tools/packages/prefix/usr/include audit/parser.cpp adapters/rk3576/hardware.cpp -o "$AU/parser"
"$AU/parser" > docs/audit/parser.txt
python3 audit/database.py
python3 audit/service.py
python3 audit/recount.py
node audit/fixtures.mjs > docs/audit/fixture.json
python3 audit/archive.py
python3 audit/ranges.py
python3 audit/closures.py
python3 audit/browser.py
python3 audit/extra.py
python3 audit/plots.py
python3 audit/bindings.py
python3 audit/deltas.py
python3 audit/probe_trace.py
python3 audit/odom.py
python3 audit/handshake.py
```

- `database.py` 按会话、设备、实例检查序号、计数器、包络、重复、单位、温度、频率与恒值。25 个百分点/秒只用于筛查内存快速变化，不能作为业务告警。`service.py`、`closures.py` 只启动副本服务，核对 HTTP、CSV、故障窗和错误范围。`handshake.py` 只观察自己启动的回环 Agent。
- `recount.py`、`ranges.py` 由 SQL 时戳和数值重算。没有引用生产统计函数。`archive.py` 直接解包公开文件，并从固定目录重读探索和实验输入。`browser.py` 留存公开页面标签，私有库仅汇总。`plots.py` 从真实 SVG 读坐标与累计高度，并按每条跨度各自的接收时刻复算。`bindings.py` 将页面文本和组合指标与文件、SQL 及所选光标比较，另核对同一视觉帧的父子段到达时差。`probe_trace.py` 在本地浏览器装入原生瀑布组件和原始 API 结果，专测 83 周期组。`fixtures.mjs`、`parser.cpp`、`odom.py`、`extra.py` 的边界值和失败输入明确属于夹具。它们不发送控制指令。
- 无原始数据库、已安装内核或站点版本改变时，保留原审计记录并写明缺证。当前机器因网络代理问题曾用 `curl --noproxy lq719.github.io` 直接访问同一公网页面，核对字节相同后再解包。

### 开发板复测

仅在可用的隔离测试机运行，文件源为项目自带图片。`board.py` 和 `repeat.py` 只在本机 ROS 域 184 工作，发现其他节点即退出。没有启动车辆和修改频率的操作。`driver.py` 读取已安装内核的三个统计函数及驱动接口，普通读不到 debugfs 时仅尝试已有的非交互只读权限，失败必须记为缺测。`board.py` 的温度停止条件只是实验保护，不能用作系统健康阈值。第三方板卡须先核对节点路径。

```bash
python3 audit/driver.py
../.venv/bin/python audit/board.py
../.venv/bin/python audit/continuous.py
../.venv/bin/python audit/repeat.py
python3 audit/cross.py
bash audit/regress.sh
```

`board.py` 单独留下本地临时会话供核对。`repeat.py` 在独立临时目录复测，写入 `repeat-board-*.tsv` 和 `repetition.json`，退出时只清除自身创建的临时目录。`regress.sh` 复用现有 CTest、业务、ROS、浏览器、回放和导出验收，每项单独保留退出码。详细日志和副本位于私有 `$AU`，禁止上传该目录。所有实测均有采样偏差，复测时要同时记录窗口、负载、设备、版本和时钟。禁止把第二轮测量数字合并成第一轮。

### 尚缺证据时的只读检查

在有授权的开发板用相同业务窗口采样。下列命令不修改硬件。`mpstat`、`pidstat`、`iostat` 需要 sysstat，进程号和接口应取自实际测试。ROS 命令只在已配置的本地隔离环境运行。不要把输出中的地址、命令行或主机标识发布到公开站点。

```bash
cat /proc/stat /proc/meminfo /proc/diskstats /proc/net/dev
cat /sys/class/devfreq/*gpu*/load /sys/class/devfreq/*gpu*/cur_freq
cat /sys/class/devfreq/*npu*/load /sys/class/devfreq/*npu*/cur_freq
cat /sys/kernel/debug/rknpu/load
cat /sys/class/thermal/thermal_zone*/type
cat /sys/class/thermal/thermal_zone*/temp
mpstat -P ALL 1 10
iostat -dx 1 10
df -B1 .
ip -s link
pidstat -t -p "$PID" 1 10
cat "/proc/$PID/smaps_rollup"
ethtool "$IFACE"
ros2 topic info /robot_vision/results --verbose
timeout 12 ros2 topic hz /robot_vision/results
timeout 12 ros2 topic bw /robot_vision/results
```

这些只能提供独立视角。GPU 需受控图形负载和同口径设备忙闲计数，整机功率需独立仪表。物理双端时延需已同步的两端、误差界、相同业务标识与收发时戳。精确违约和停车验证需要业务配置中的释放时刻、绝对截止和独立反馈，模型准确性需要带标注的预测明细。无这些证据应保持 BLOCKED。上述命令不会自动补出缺失的历史事实。

### 反查和报告

```bash
python3 audit/issues.py
python3 audit/catalog.py
python3 audit/reverse.py
python3 audit/appendix.py
python3 audit/verify.py
ruff check --select F,I audit
node --check audit/sites.mjs
node --check audit/fixtures.mjs
bash -n audit/regress.sh
git diff --check
```

`issues.py` 保存逐项问题卡，`catalog.py` 做定义和控件关联。`reverse.py` 检查索引、证据和五份库哈希，同时通过 `pending.py` 重建逐项缺证清单。`appendix.py` 仅更新主报告的附表，保留人工判断段落。数据和代码变更后需重新核定问题卡、条件候选、正文总数和状态，不能仅因为脚本退出 0 将未核项改为通过。
