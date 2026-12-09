# 14　从实时采样读到已提交历史

Server 每次启动创建 session，一个会话可包含多个设备，设备重启以 instance 区分。records 的联合主键为 (session,id)，保存双端时间、样本序号及完整 JSON。devices 存 Git 版本、系统、硬件和运行参数。events 以 (session,id,ordinal) 关联原样本。incidents、incident_records 与 artifacts 组成故障窗口和诊断索引。[建表与写事务](../../../robotscope/server/history.py) · [查询条件](../../../robotscope/server/query.py)

writer 持独占文件锁，一条 SQLite 连接执行组提交。每批最多 16 条，提交成功才更新已写计数。网页、导出和写入各自使用独立连接；WAL 允许并发读已提交快照。长时间打开读事务会延迟 WAL 回收。默认保留最近 20 次会话，按配额提前回收旧会话。若只剩当前会话仍达到上限，停止成功写入并报告错误。

```bash
python3 - <<'PY'
import sqlite3
with sqlite3.connect('file:robotscope/data/history.sqlite?mode=ro', uri=True) as c:
    print(c.execute('pragma journal_mode').fetchone())
    print(c.execute('select id,state,started_ms,ended_ms from sessions order by started_ms desc limit 3').fetchall())
PY
robotscope/scripts/run export --format report
```

用同一 session/id 对照 SSE 和 records 返回值。SSE 已看到的值可能仍在队列；提交前遇到断电或队列覆盖时，这一部分无法从历史恢复。synchronous=FULL 依赖文件系统和设备实际执行同步。整机丢电性能需要专门台架测试。面试题是为何不能直接拷贝运行中的主数据库文件，并说明 backup API 与干净停服两种归档方式。[故障恢复与一致性测试](../../../robotscope/tests/test_storage.py)
