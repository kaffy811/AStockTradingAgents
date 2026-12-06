# suggest34：状态、证据与 SSE 一致读取

日期：2026-11-24。范围为尚未挂入生产入口的 `PostgresTemplateRuntime` 零模型报价链路。本轮无生产、部署、付费模型、供应商调用、预算或线上开关改动。

## 问题与实现

READ COMMITTED 允许一条 SELECT 读到旧 running，下一条 SELECT 读到新提交的答案或事件。写侧原子提交并不能保证读侧的多条查询看到同一版本。修复前，把审阅的三项事务探针纳入正式测试，复现为 **2失败、1通过**；保留原始日志。

`backend/app/ai_engine_v2/postgres_runtime.py` 新增 `_read_snapshot()`：

```python
async with asyncio.timeout(3), self.sessions() as db:
    async with db.begin():
        await db.execute(text(
            'SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY'
        ))
        yield db
```

- SET 在第一条数据查询前执行，只作用于本次事务，不修改数据库或连接池的默认隔离级别。
- `status()` 将 owner/turn、答案、证据归档、关联 packet 和 `last_seq` 放在同一读取快照内。
- `evidence()` 使用相同入口。若快照在提交前，返回 `409 / ANSWER_NOT_COMMITTED`；下一次查询可以读到完整已提交证据，不混用版本。
- SSE 每轮单独使用该入口，将本轮事件全部取出，结束事务并关闭会话后才逐条校验、yield 或 sleep。下一轮建立新快照，因此不会一直停留在旧 running。
- 普通 SELECT 不增加业务行锁；三秒短事务边界覆盖读取与校验。错误和取消通过上下文管理器回滚并释放连接，不捕获完整性异常伪装 running。
- 已存在的 owner、run、请求/上下文绑定、哈希、模板复算和事件序号检查均保留。快照一致并不等于来源数据真实。

```mermaid
sequenceDiagram
    participant R as status / evidence / SSE poll
    participant DB as PostgreSQL
    participant W as worker
    R->>DB: BEGIN + REPEATABLE READ READ ONLY
    R->>DB: SELECT owner / turn（建立快照）
    W->>DB: 原子提交答案、证据、事件及终态
    R->>DB: 在同一快照读取答案、packet、事件/cursor
    DB-->>R: 一致的旧版本或新版本
    R->>DB: 结束事务并释放连接
    Note over R: 返回结果或发送已校验事件；等待不占连接
    R->>DB: 下一次轮询建立新快照
    DB-->>R: 完整已提交答案
```

## 提交后异常的资源清理

首次修复后运行81项虽通过，但有连接回收警告。追加连接池断言后，定位到既有 `after_commit` 故障注入：答案保持 succeeded/1份答案/1条done，但存在1条未归还连接。

最终写事务改为 `async with asyncio.timeout(3), self.sessions() as db, db.begin():`，让会话清理独立于事务退出，即使事务退出抛错，外层会话仍关闭。保留原故障注入和成功数据断言，新增连接占用归零断言。此检查只证明本机该异常路径，不代表真实网络 ACK、付费调用或结算故障已验收。

## 验证与复跑

正式测试 `backend/tests/test_ai_engine_v2_consistent_reads.py` 共11项真实隔离PG测试：

1. 读取旧 turn 后提交，状态仍为一致的 running/空答案/seq1，之后完整回读。
2. 验证后提交，SSE仍按seq1/2/3交付各一次，断线恢复只读余下事件。
3. 提交后确认异常，成功答案/终态保留且连接归还。
4. 证据查询交错提交，返回准确待提交状态，随后读取核验归档。
5. 状态验证后、读取cursor前提交，不出现旧状态搭配新cursor。
6. 事务只读、REPEATABLE READ；写入被拒绝；之后默认仍 READ COMMITTED/可写。
7. SSE yield、轮询等待、取消时不占连接。
8. 读取事务中取消，连接归还且后续读取正常。
9. 错误answer事件拒绝。
10. 错误done事件拒绝。
11. 事件序号缺口拒绝。

原70项及新增11项共 **81通过、0跳过**，其中21项使用真实本机隔离PG，包含原双进程worker、提交回滚、跨账号/跨run/hash拒绝、旧上下文保护。参考契约另34项通过，未当作新运行链路证明。前端未改，1045项和构建是suggest34的既有复验基线，本轮没有重复宣称重跑。

有已初始化的独立临时数据库时：

```bash
PYTHONPATH=backend backend/.venv/bin/python -m pytest -q \
  backend/tests/test_ai_engine_v2_foundation.py \
  backend/tests/test_ai_engine_v2_postgres.py \
  backend/tests/test_ai_engine_v2_review_regressions.py \
  backend/tests/test_ai_engine_v2_consistent_reads.py
```

仅允许测试夹具限定的私有临时socket或CI隔离库；未配置的skip不能算通过。本机初始化/清理脚本和前后日志位于 `HKNA/update_report/assets/ai-engine-v2-r34-remediation-20261124/`。CI工作流已加入新测试文件，不注入生产或模型密钥、不部署。

本轮不改变DDL、HTTP或事件结构；对照11份Schema与OpenAPI，不覆盖导出文件。120条应用回执仍为0；缺回执门禁继续拒绝。

## 下一步边界

先独立复验本次并发读取修复，再推进正式主数据/来源授权与归档、死亡确认和安全接管、同一冻结候选的120条真实应用及登录/浏览器/负载/回切/交易日观察。当前代码摘要仅标识本机受检文件，不是正式发布候选，也不构成上线放行。
