# 从 V3.1 迁移与回滚

## 保留旧版本与数据

本次以 optimization 的 `c6c4c1a` 为基线，仅修改 robotscope。无需重置原仓库。保留旧构建，另用 build-edge。旧库先在原机器停写，采用 SQLite 备份 API 获得一致副本，再操作副本。以下例子在原板端执行，输入实际数据库路径。若数据库来自 PC，在 PC 目录执行等价步骤。

```bash
cd ~/robot_vision
read -erp '原 SQLite 文件路径 ' ORIGINAL
backup_dir="$(mktemp -d "$HOME/robotscope-backup-XXXXXXXX")"
python3 - "$ORIGINAL" "$backup_dir/history.sqlite" <<'PY'
from contextlib import closing
from pathlib import Path
import sqlite3,sys
with closing(sqlite3.connect(Path(sys.argv[1]).resolve().as_uri()+"?mode=ro",uri=True)) as src:
    with closing(sqlite3.connect(sys.argv[2])) as dst:
        src.backup(dst)
        print(dst.execute("PRAGMA quick_check").fetchall())
PY
echo "$backup_dir/history.sqlite"
robotscope/scripts/run history --db "$backup_dir/history.sqlite" --port 9413
```

从该设备浏览器打开 http://127.0.0.1:9413/ ，可将已关闭的副本用 scp 复制到 PC 再执行 history。浏览结束按 Ctrl+C。升级时新建 edge.sqlite 保留旧库供随时回读。新增事件时间索引在可写库初始化时建立，旧只读库无需 DDL。旧记录没有的统计显示未知。

## 滚动升级

1. 先升级 PC Server 和 Receiver，再升级 Edge。HTTP 原路由、查询参数、旧字段与 SQLite 表结构沿用。/api/profile 增加 integrity，旧前端可忽略。使用新前端时刷新浏览器缓存。
2. RSCP v1 保持帧头与原类型。无 zlib 协商回退 JSON。旧端不支持 Trace 类型 6 或紧凑回调时，升级前用裸 Agent，取消 ROBOTSCOPE_TRACE，单独启动旧格式 Observer。新受管 remote 默认带紧凑回调和远端分位计算，应与同版本 PC 配对。
3. `run local` 保留 config/agent.json。裸 `run agent` 未传配置时改为 Lite，显式 `--config robotscope/config/agent.json` 恢复原参数。裸 `run ros` 没有显式相机、业务、紧凑或订阅参数时默认白名单。要观察原业务集合请显式 `--business-topics`。旧配置不需要补新字段，手写文件应去掉未识别键。旧的 SSH -L 仍可用，勿与 -R 抢相同端口。
4. 录制清单、分段、数据验证和补传独立。未完成的旧录制先正常关闭并 verify，升级后用新 session。部署切换不自动迁移旧任务图片、bag 或数据库。

## 立即切回同机 Local

先按[停机步骤](user_guide.md#7-正常停止及历史回放)停止原监控角色和 SSH，保留主业务。板上可打开新的 Local 服务，数据库选独立路径。前台 Ctrl+C 即可退出。

```bash
cd ~/robot_vision
export ROBOTSCOPE_BIN="$PWD/robotscope/build-edge"
export ROBOTSCOPE_TRACE="rs-$(id -u)-exploration-20"
robotscope/scripts/run local --config robotscope/config/agent.json --db "$PWD/robotscope/data/fallback.sqlite" --device rk3576
```

PC 若需访问板上回环页面，可单独本地转发，然后访问 http://127.0.0.1:19410/ 。

```bash
read -rp '板端 IPv4 ' BOARD
ssh -NT -o ExitOnForwardFailure=yes -L 127.0.0.1:19410:127.0.0.1:9410 "cat@$BOARD"
```

## 完整恢复旧程序

需要和旧版本行为完全一致时，另解压历史源码并原生编译。这个过程不会更改工作区或主业务文件。保留原备份，新采集另用旧版专用数据库。

```bash
cd ~/robot_vision
old="$(mktemp -d "$HOME/robotscope-legacy-XXXXXXXX")"
git archive c6c4c1a robotscope | tar -xf - -C "$old"
cmake -S "$old/robotscope" -B "$old/robotscope/build" -DCMAKE_BUILD_TYPE=Release -DBUILD_TESTING=OFF -DCMAKE_PREFIX_PATH="$PWD/robotscope/build-tools/packages/prefix/usr"
cmake --build "$old/robotscope/build" -j2
ROBOTSCOPE_BIN="$old/robotscope/build" "$old/robotscope/scripts/run" local --device rk3576 --db "$old/legacy.sqlite"
```

若本地没有指定提交，需要先在含该提交的完整项目仓库生成归档。不要对含未提交工作的仓库运行强制 checkout 或 reset。
