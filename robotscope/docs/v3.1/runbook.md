# V3.1 数据准确性测试运行手册

## 直接看回放

在验收机上双击 `robotscope/build-showcase-v31/index.html`。旁边的 `legacy/index.html` 是第 13、30 帧旧案例。两份均可断网播放。要从 SQLite 查看新样本，在仓库根目录的 Bash 执行以下命令。

```bash
cd /home/cat/robot_vision
robotscope/scripts/run history --port 0 --db robotscope/data/v3.1-private/vision.sqlite --lab-root robotscope/docs/evidence/lab
```

`--port 0` 让系统选择空闲端口。使用终端实际输出的地址并在末尾加 `/#latency` 或 `/#network`。旧库可将数据库路径换成 `robotscope/data/v3-acceptance-20261213/vision.sqlite`。已经运行的旧 Python 进程需要重启才能载入新后端。要保留它就用另一个端口。数据库只在验收机本地保留，克隆源码不会自动得到这些数据。

## 复核已保存的证据

在验收机用下列命令只读核对上轮材料、历史库、本次三份主要采集库、页面和指标的映射、数值对照、测试结果及两个 HTML 的 SHA-256。最后一行单独检查这次交付的证据文件。这里不会重新采集或启动 ROS 2。

```bash
cd /home/cat/robot_vision/robotscope
python3 tests/v31/verify.py
sha256sum --check --quiet docs/v3.1/SHA256SUMS
```

核对结果见[完整性复核](verify.txt)和[代码检查](checks.txt)。仅取到源码和文档的机器可执行最后一行。清单相对于 `robotscope`，覆盖 `docs/v3.1` 中除清单自身外的文件。重新构建或测试后如遇哈希不同，先定位变化并复核新输出，保存新版本证据。

## 编译和普通软件回归

依赖沿用 [V3 测试说明](../v3_tests.md)。需要 ROS 2 Humble、C++17、CMake、项目已有的 Python 环境、Playwright 与 Chromium、Node 和现有格式工具。这里使用验收机已安装的包。若使用系统安装，可省去 `build-tools`、`build-browser` 的路径。Node 需支持直接导入该项目的 ES 模块，本次使用 24。

```bash
cd /home/cat/robot_vision
source /opt/ros/humble/setup.bash
export ROS_LOCALHOST_ONLY=1 ROS_DOMAIN_ID=181 PYTHONDONTWRITEBYTECODE=1
export CMAKE_PREFIX_PATH="$PWD/robotscope/build-tools/packages/prefix/usr:$CMAKE_PREFIX_PATH"
export LD_LIBRARY_PATH="$PWD/robotscope/build-tools/packages/prefix/usr/lib/aarch64-linux-gnu:$LD_LIBRARY_PATH"
export PYTHONPATH="$PWD/robotscope/build-browser/pkg:$PYTHONPATH"
export PLAYWRIGHT_BROWSERS_PATH="$PWD/robotscope/build-browser/cache"
export PATH="$PWD/robotscope/build-tools/format/bin:$PATH"
export AU="$PWD/robotscope/build-v31"
export ROBOTSCOPE_BIN="$AU/build" SCOPE_BIN="$AU/build"
cmake -S robotscope -B "$ROBOTSCOPE_BIN" -DCMAKE_BUILD_TYPE=Release
cmake --build "$ROBOTSCOPE_BIN" -j1
ctest --test-dir "$ROBOTSCOPE_BIN" --output-on-failure
.venv/bin/python -m unittest tests.test_vision tests.test_patrol tests.test_semantic_camera
cd robotscope
mkdir -p "$AU/tests"
cp -n data/v3-acceptance-20261213/*.sqlite data/field.sqlite data/selfcheck.sqlite "$AU/tests/"
"$ROBOTSCOPE_BIN/quality-test"
python3 tests/v31/legacy.py
python3 tests/v31/clock.py
python3 tests/v31/boundaries.py
node tests/v31/quality.mjs
python3 tests/v31/contract.py
```

`boundaries.py` 需要本地 Git 中的 `1fcf564`，用于独立重放仅有回环网卡的错误。增加新驱动时，先保存该驱动的格式、拓扑和窗口证据。在 `tests/v31/hardware.cpp` 加入有效零、满载、缺核、畸形文本、权限和多节点用例。资料不足时只公开原文和原因。

## 两份归档与浏览器

以下命令从 `robotscope` 目录继续执行。构建只读连接核对完整 SHA-256、设备、会话、实例、样本、阶段、视觉帧、参考帧、最慢帧及故障记录。新采集不能直接替换现有演示库。`reviewed.json` 是发布边界，变更前需独立检查内容、敏感字段及统计。

```bash
python3 showcase/build.py --db "$AU/tests/vision.sqlite" --out build-showcase-v31/legacy/index.html
cp build-showcase-v31/legacy/index.html "$AU/branch.html"
python3 showcase/build.py --db data/v3.1-private/vision.sqlite --out build-showcase-v31/index.html
python3 showcase/check.py "file://$PWD/build-showcase-v31/legacy/index.html" --db "$AU/tests/vision.sqlite"
python3 showcase/check.py "file://$PWD/build-showcase-v31/index.html" --db data/v3.1-private/vision.sqlite
python3 tests/v31/ui_checks.py
python3 tests/v31/views.py
python3 tests/v31/event_windows.py
python3 tests/v31/proof.py
python3 tests/v31/recount_old.py --extended
python3 tests/v31/svg.py
```

`views.py` 捕获 20 个页面及子页签，`proof.py` 读取真实 DOM、原库、`short-driver.jsonl` 与已打包记录。`svg.py` 对旧片段反解屏幕坐标，`proof.py` 对新包另验 11 个分核均值点。`recount_old.py` 重用上一版独立 SQL 与统计脚本，重定向输出并按旧库缺失语义核对。不要直接运行会向 `docs/audit` 写入的旧脚本。

需要执行完整 ROS 2 和页面回归时，先按 [原构建步骤](../v3_tests.md) 构建并安装 `autonomous_exploration`。在本机复用 `/tmp/rs-audit/ros` 和同级 `install`，运行 `ROS_BUILD=/tmp/rs-audit/ros bash tests/v31/regress.sh`。其他环境将 `ROS_BUILD` 指向实际 CTest 构建目录。脚本在目录不存在时跳过该套测试，必须核对 `tests.txt` 中有 `ros-core` 且通过 11 项后才能认定已运行。测试只用隔离 ROS 域，避免连接机器人。`tests/v31/ledger.py` 在完成归档和板端证据后生成指标表和反向覆盖结果。保留 `docs/v3.1` 的副本后再在独立工作副本中复跑，会更新本版同名结果文件。

## 分核读数与最低权限

默认普通用户直接读取可信接口。读取失败时核对 `hardware.npu.quality`、`reason` 和内核 debugfs 挂载情况。不需要修改内核、权限、governor 或频率。若部署管理员已授权读取 `/sys/kernel/debug/rknpu/load`，可使用以下两种方式之一。

- 对固定节点已有直接只读权限时可不启用辅助程序。使用快照时，直接可读用户省去 `--authorized-cat`。
- 当前用户仅有固定命令的既有授权时，辅助程序以普通用户运行，单次调用 `sudo -n -- /usr/bin/cat /sys/kernel/debug/rknpu/load`。管理员可在部署时单独审核并撤销这个固定路径的读取授权。本次未改 sudoers、debugfs 权限或服务身份。

在已启动本机 Receiver 的环境中执行，替换为实际接收端口和设备名称。快照写入普通用户私有目录，临时文件原子替换，普通用户可写的快照依赖该用户及主机可信。没有匹配权限时保持不可用，不要伪造快照。

```bash
snapshot_dir=$(mktemp -d)
export ROBOTSCOPE_RKNPU_SNAPSHOT="$snapshot_dir/rknpu.json"
python3 scripts/rknpu_snapshot.py "$ROBOTSCOPE_RKNPU_SNAPSHOT" --authorized-cat >"$snapshot_dir/source.jsonl" &
sampler_pid=$!
"$ROBOTSCOPE_BIN/robotscope-agent" --device rk3576 --port 9411
kill "$sampler_pid"
unset ROBOTSCOPE_RKNPU_SNAPSHOT
```

长期运行时管理辅助进程的生命周期并轮转输出。只需实时值可重定向输出至 `/dev/null`。停止辅助进程后过期样本保留实际年龄，负载置空。撤销管理员提供的访问权需由授权方操作。不要让第二个程序同时读该驱动，个别驱动读取可能改变统计窗口。

## 真实板端复测

本轮的原始试验位于 `build-v31/{vision-run,stability,stability-full,stability-render,short/on}`。主要原库另存在 `data/v3.1-private/{vision,board,stability}.sqlite`。哈希见 [local-sources.tsv](local-sources.tsv)。这些目录不随 Git 提交。控制实验、日常展示和软件测试使用各自的数据。`stability-first` 和 `stability-before` 保留了验证脚本早期的分页与异步取样问题。

在独立工作副本中选择新的 `AU` 和构建路径，避免覆盖本轮记录。`health.py` 初次使用时生成启动周期摘要，已有摘要与当前启动周期不符会停止负载测试。新启动周期需要另建证据目录，在独立副本内归档旧的 `docs/v3.1` 再创建同名空目录。板端测试创建全新子目录，拒绝覆盖。先核对内存、供电、温度及系统日志，保留之前意外重启的调查现场。相同会话内如发生异常停止压力验证。

```bash
python3 tests/v31/health.py before
python3 tests/v31/permission.py
python3 tests/v31/gpu.py
../.venv/bin/python tests/v31/board_check.py
../.venv/bin/python tests/v31/stability.py
../.venv/bin/python tests/v31/short.py
python3 tests/v31/health.py after
```

`board_check.py` 和 `short.py` 分别使用本机隔离域 184、187，要求空域。二者发布固定图片，使用现有 RKNN 模型，未控制底盘。`gpu.py` 要求真实 OpenCL GPU。`stability.py` 依次测试单核分配、回环 UDP、断线和恢复。测试阈值为可用内存高于 380,000 KiB、最高温低于 78 °C，仅为这次实验的主动停止条件。`field_proof.py` 核对本轮五份新采集，包括两次早期验证用的保留库。复跑不产生早期失败库时，请单列实际试验目录，不要替换或伪造历史证据。

## 验收与回滚

按 [问题表](issues.tsv) 检查每项。参考值与 DOM 不符时先核对会话、实例、序号、时间域、取样窗口、显示舍入和渲染帧。没有独立证据就保留未验证状态。尤其要区分业务原文、系统统计、估计值和不可用状态。

发布与回滚的范围见[验收报告](../DATA_ACCURACY_REMEDIATION.md)。不要把整个工作区、测试目录、原始日志、SQLite 或未审查文件上传到 Pages。
