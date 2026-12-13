# 复现测试与验收命令

所有命令从仓库根目录执行。可逐块运行，后续命令沿用前一块的环境变量。实际使用的设备、域、参数和分阶段失败重测见[开发日志](v3_development_progress.md)。除真实板端 NPU 和内核读数外，ROS、压力、时钟注入及控制试验均在隔离环境进行。本次没有启动真实底盘。

## 构建与软件回归

```bash
source /opt/ros/humble/setup.bash
export ROS_LOCALHOST_ONLY=1 ROS_DOMAIN_ID=161
export CMAKE_PREFIX_PATH="$PWD/robotscope/build-tools/packages/prefix/usr:$CMAKE_PREFIX_PATH"
export ROBOTSCOPE_BIN="$PWD/robotscope/build-v3" SCOPE_BIN="$PWD/robotscope/build-v3"
export PYTHONDONTWRITEBYTECODE=1
tmp=$(mktemp -d)
cmake -S robotscope -B "$ROBOTSCOPE_BIN" -DCMAKE_BUILD_TYPE=Release
cmake --build "$ROBOTSCOPE_BIN" -j2
ctest --test-dir "$ROBOTSCOPE_BIN" --output-on-failure
.venv/bin/python -m unittest tests.test_vision tests.test_patrol tests.test_semantic_camera
cmake -S ros2_ws/src/autonomous_exploration -B "$tmp/ros" -DCMAKE_BUILD_TYPE=Release -DCMAKE_INSTALL_PREFIX="$tmp/install" -DPython3_EXECUTABLE=/usr/bin/python3
cmake --build "$tmp/ros" -j2
cmake --install "$tmp/ros"
export AMENT_PREFIX_PATH="$tmp/install:$AMENT_PREFIX_PATH"
ctest --test-dir "$tmp/ros" --output-on-failure
python3 robotscope/tests/motion_trace.py --ros-build "$tmp/ros" --db "$tmp/motion.sqlite"
```

- [Release 24/24](evidence/deployment-ctest.txt)，84.16 秒，无跳过。原版本 [14/14](evidence/baseline-ctest.txt)，78.30 秒。用例集合变化，不能用耗时差判断平台性能。
- 新增 probe、realtime、motion、feedback、clock、frame、trace、metrics、profile、alerts。覆盖 C++ 并发投递、消费守恒、已知时间注入、父子关系、间隔、截止、重复、实例隔离、乱序、重启、限长与告警。8 个并发客户端轮询同名设备的 3 个实例，核对 96 次查询。服务端退出、重启与重连由 integration 验证。
- 原有 core、storage、observations、missions、ros、integration、ros_loop、preview_loop、collection_session、collection_dataset、collection_spool、collection_ros、collection_replay、collection_limits 全部保留。迁移另以旧库副本验证，[计数](evidence/migration.txt)。
- [业务单测 36/36](evidence/vision-tests.txt)，[ROS 11/11](evidence/ros-ctest.txt)。实际规划核心测试在相同名称的本机追踪通道下采集，见[核心 32/32 和阶段数](evidence/plan-core.txt)。[安全夹具结果](evidence/ros-motion.txt)为 3 个测试进程共 546 周期，首周期无相邻差，543 个周期可计算间隔。

## 静态与运行时检查

测试机已有本地 Ruff 和可执行的 Node.js 24。若使用系统安装，按本机路径设置 PATH。基线分支应在当前仓库可读。

```bash
export PATH="$PWD/robotscope/build-tools/format/bin:$PATH"
git diff --check
find robotscope/dashboard -name '*.js' -exec node --check {} \;
{ git diff --name-only 432ddbf -- '*.py' robotscope/scripts/run
  git ls-files --others --exclude-standard -- '*.py'
} | sort -u | xargs -r ruff check --select F
cmake -S robotscope -B "$tmp/asan" -DROBOTSCOPE_SANITIZER=address -DCMAKE_BUILD_TYPE=Debug
cmake --build "$tmp/asan" -j2 --target scope-test probe-test realtime-test
ASAN_OPTIONS=detect_leaks=1 ctest --test-dir "$tmp/asan" -R '^(core|probe|realtime)$' --output-on-failure
python3 robotscope/tests/scheduling.py
python3 robotscope/tests/trace_soak.py --seconds 120
python3 robotscope/tests/trace_soak.py --seconds 360
```

[ASan 3/3](evidence/asan-ctest.txt)，启用泄漏检查。没有对整套 ROS 或 Chromium 宣称 ASan 覆盖。Ruff F、全量 Dashboard JS 语法和 Git 空白检查通过。[调度实测](evidence/scheduling.txt)验证深度开关自动失效。[稳定性窗口](performance_optimization.md#稳定性范围)验证了有界存储、重复输入、告警保护、关闭排空与容量。更长复测可在独立测试机运行 `python3 robotscope/tests/trace_soak.py --seconds 7200`，该时长尚未执行。

## 浏览器和 API

本机 Playwright 和 Chromium 使用原工作区依赖。数据库副本在 `robotscope/data/v3-acceptance-20261213`，文件不进入版本控制。历史工作台还使用原项目任务、视觉与实验文件。首次复现时按[升级说明](v3_architecture.md#升级与回滚)生成旧库副本。下列断言针对本次固定归档，其他业务数据不保证存在相同的帧号、异常类型和任务。

```bash
export PYTHONPATH="$PWD/robotscope/build-browser/pkg:$PYTHONPATH"
export PLAYWRIGHT_BROWSERS_PATH="$PWD/robotscope/build-browser/cache"
export LD_LIBRARY_PATH="$PWD/robotscope/build-tools/packages/prefix/usr/lib/aarch64-linux-gnu:$LD_LIBRARY_PATH"
archive=robotscope/data/v3-acceptance-20261213
field=robotscope/data/field-v3-copy.sqlite
python3 robotscope/tests/dashboard_context.py
python3 robotscope/tests/dashboard_smoke.py
python3 robotscope/tests/dashboard_smoke.py --archive "$field"
python3 robotscope/tests/dashboard_workbench.py --db "$field" --incident-db "$field" --screenshots "$tmp/workbench"
python3 robotscope/tests/dashboard_v3.py "$archive/vision.sqlite"
for part in zh stats trend waterfall diagnosis correlation control budget empty
do
  db="$archive/vision.sqlite"
  case "$part" in
    control|budget) db="$archive/motion.sqlite" ;;
    empty) db="$field" ;;
  esac
  python3 robotscope/tests/dashboard_latency.py "$db" --case "$part" --out "$tmp/$part.png"
done
python3 robotscope/tests/dashboard_jitter.py "$archive/motion.sqlite"
python3 robotscope/tests/dashboard_profile_live.py
python3 robotscope/tests/dashboard_alert.py
python3 robotscope/tests/dashboard_lab.py "$archive/vision-long.sqlite" robotscope/docs/evidence/lab
python3 robotscope/tests/test_frame.py "$archive/vision-long.sqlite"
python3 robotscope/tests/dashboard_cost.py --module robotscope --seconds 12
robotscope/scripts/run export --db "$archive/vision.sqlite" --format report
```

[浏览器输出](evidence/browser.txt)覆盖四种桌面尺寸与原 19 个视图、13 种诊断、窄屏、旧库和空库、故障与任务导出、PID 重用、SSE 重连和重复切换。9 个时延页面用例逐项核对接口、中文、近秩与分箱、图例、缩放、线程、点击和页面错误。额外用例覆盖双向误差门限、13 个实测哈希区间、暂停时查询冻结、单 SSE、一次告警和一次恢复、黑匣子双向跳转以及 11 项实验的原始值和中文报告。`dashboard_lab.py` 会更新本机 `docs/screenshots/lab.png`。

[基准与 11 项实验命令](latency_benchmark.md)列出两种模型运行时、监控开关和输入参数。不能在机器人工作域注入测试或人为阻塞。跨设备检查遵循[双机条件](clock_sync.md#复核)。
