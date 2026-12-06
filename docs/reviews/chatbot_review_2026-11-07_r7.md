# TradingAgents Chatbot 第七轮验收

2026-11-07 · `release/demo-staging` · 工作树基线 `e457475a99acd7c6d475d27abb379854fc741206`。开发报告所列 8 个文件指纹全部一致。本轮核对 R6 三项回归，并在临时 PostgreSQL 和公开供应商样本上推进 R7。使用范围沿用人工核对的个人研究。 [开发与验收报告](/Users/kaffy/Documents/TradingAgents/HKNA/update_report/update_190.md) · [R6 复评](/Users/kaffy/Documents/TradingAgents/docs/reviews/chatbot_review_2026-11-07_r6.md) · [R7 关口](/Users/kaffy/Documents/TradingAgents/docs/reviews/chatbot_review_2026-11-07_r5.md:182)

## 1. 执行摘要

第六轮三个原反例通过。真实 PostgreSQL 17.11 验证了回放隔离、快照不可变、删除级联、提交失败回滚和迁移演练。同会话并发复现 1 项 P1 死锁，弱化会话行锁的对照得到明确版本冲突。新浪报价和东方财富 K 线已取得公开样本，复权因子和财报披露版本仍待验。R7 部分通过。

## 2. 调用链与既有问题关闭

```text
R6 路径  报告期与报告 ID → 选库/缓存 → 检索
         历史范围 → 能力门禁 → 当前工具或限制说明
         报价候选 → 元数据和数值验证 → 缓存、卡片、事实
R7 路径  已核验结果 → 写助手消息和快照 → 锁会话并核对版本 → 提交 → SSE
         回放请求 → 会话和消息归属 → 正文与快照哈希 → 证据响应
```

| R6 问题 | 本轮结论 | 依据 |
|---|---|---|
| 01 财报期间和 ID | 原反例关闭 | 完整日期参与选期，正文和 API 的 ID 冲突时数据库和检索均未调用。两种年份数组顺序及有效缓存正例通过。 [选期与 ID 回归](/Users/kaffy/Documents/TradingAgents/backend/tests/test_chat_review_r6.py:33) · [冲突回归](/Users/kaffy/Documents/TradingAgents/backend/tests/test_chat_review_r6.py:74) |
| 02 相对历史窗口 | 原反例关闭 | 昨日、上周和继承时点的请求在未验证历史能力时拦截，当前 EOD 和默认 K 线零调用。明确改问最新的正例通过。 [窗口与追问回归](/Users/kaffy/Documents/TradingAgents/backend/tests/test_chat_review_r6.py:124) |
| 03 无效报价阻断回退 | 原反例关闭 | 有时点无可发布值的候选被跳过，合格备选进入缓存。部分合法数值、零涨跌幅和全失败用例通过。 [报价回归](/Users/kaffy/Documents/TradingAgents/backend/tests/test_chat_review_r6.py:171) |

## 3. 问题清单

| # | 严重度 | 维度 | 位置 | 问题描述 | 事实与推断 | 影响 | 修复建议 |
|---|---|---|---|---|---|---|---|
| R7-01 | P1 | A/D | `_save_assistant_message_id`、`chat_memory._load` | 两个 SSE 保存事务先各自插入助手消息，再尝试锁定同一会话，存在锁升级死锁 | 【事实】真实 PostgreSQL 两连接复现 `40P01`。【推断】线上发生率取决于并发时序 | 一条请求可因数据库死锁失败，且绕过预期的应用版本冲突分类 | 更新会话元数据的事务使用与外键检查兼容的锁，保留版本校验及提交后发布 |

**R7-01 · 同会话并发落库死锁。** 以真实 PostgreSQL、项目 ORM 外键和实际助手保存事务运行两个连接。两条请求读取同一上下文版本。测试在助手消息和证据 flush 后设置同步点，然后放行两边继续执行。基线一边提交，一边抛出 `40P01`，库中仅保留一份成功正文及快照，上下文版本为 1。原因是子表插入的外键检查持有会话行 `FOR KEY SHARE`，两边随后都请求与之冲突的 `FOR UPDATE`。另一次只在测试进程把这一会话锁替换成 `FOR NO KEY UPDATE`，结果为一边提交、一边明确返回 `CHAT_CONTEXT_VERSION_CONFLICT`，正文、快照和版本计数一致。业务文件保持原样。 [外键](/Users/kaffy/Documents/TradingAgents/backend/app/models/chat.py:72) · [消息和快照 flush](/Users/kaffy/Documents/TradingAgents/backend/app/services/chat_service.py:568) · [SSE 保存顺序](/Users/kaffy/Documents/TradingAgents/backend/app/agents/chat_streaming.py:726) · [会话行锁](/Users/kaffy/Documents/TradingAgents/backend/app/agents/chat_memory.py:78) · [版本检查](/Users/kaffy/Documents/TradingAgents/backend/app/agents/chat_memory.py:139) · [PostgreSQL 17 行锁](https://www.postgresql.org/docs/17/explicit-locking.html) · [PostgreSQL 外键检查源码](https://github.com/postgres/postgres/blob/REL_17_STABLE/src/backend/utils/adt/ri_triggers.c#L355)

```python
    db.add(msg)
    await safe_flush(db, context="save_assistant_message")
    if evidence is not None:
        db.add(ChatEvidenceSnapshot(
```

```python
    if for_update:
        stmt = stmt.with_for_update().execution_options(populate_existing=True)
    session = (await db.execute(stmt)).scalar_one_or_none()
```

## 4. R7 真实环境验收

临时实例使用 PostgreSQL 17.11 和私有 Unix 套接字。用 ORM 创建用户、会话、消息三张前置表，在临时库标记前序 revision 后执行实际证据迁移。验证范围覆盖本次迁移与相关事务，完整部署库历史迁移和登录链仍待候选环境复核。两个测试身份由验收框架注入，回放路由、SQL、哈希和数据库均使用真实实现。实例已停止，测试数据已清理。 [证据迁移](/Users/kaffy/Documents/TradingAgents/backend/alembic/versions/2026_11_07_0001_chat_evidence_snapshots.py:12) · [回放 API](/Users/kaffy/Documents/TradingAgents/backend/app/routers/chat.py:157) · [临时 PostgreSQL 包来源](https://github.com/leinelissen/embedded-postgres)

| 项目 | 结果 |
|---|---|
| 真实归属和哈希回放 | A 回放为 200，可用两端价格复算收益，响应为 `no-store`。B 用相同会话与消息 ID 为 404。软删会话后 A 回放为 404。 |
| 快照不可变和清理 | 直接 UPDATE 被触发器拒绝，原哈希保持一致。物理删除助手消息后快照级联删除。 |
| 提交失败与 SSE | 延迟约束触发器在 COMMIT 拒绝测试助手正文。正文、证据和会话上下文一并回滚，受检正文和卡片均未发布，SSE 返回失败状态。用户输入已由独立事务保存，普通失败消息可保留。 |
| 迁移 | 在临时库执行 `t8u9v0w1x2y3 → u9v0w1x2y3z4 → t8u9v0w1x2y3 → u9v0w1x2y3z4`。降级移除快照表和触发函数，重升后回放正例为 200。 |
| 同会话并发 | 当前候选复现 R7-01。测试进程对照达到明确版本冲突。 |

| 供应商样本 | 结果与边界 |
|---|---|
| 新浪 `600519.SH` 报价 | 真实公开响应含观察时间。实际适配器将 2026-11-06 15:34:59 中国时间转换成 07:34:59 UTC，报价契约接受 CNY、价格及涨跌幅。CNY 来自已声明的 A 股适配器规则。 |
| 东方财富报价 | 本次适配器未取得有效响应。其实际报价观察字段仍待样本验收。 |
| 过期缓存 | 用上述新浪公开响应固定字段，模拟过期和实时源故障。真实缓存回退、卡片和两条报价事实保留 `stale` 状态及同一观察时间。 |
| 东方财富 K 线 | 同一窗口取得不复权和前复权请求的两组公开响应，均能从端点复算收益。本窗口两组结果相同，复权因子版本及跨除权窗口尚待验。 |
| 财报与披露版本 | 未取得可与正式报告及 Tushare 字段逐条对照的具名样本。该项继续待验。 |

## 5. 下一批收尾

1. **先收口 R7-01。** 对更新会话非键字段的保存路径验证 `FOR NO KEY UPDATE`，继续保留会话归属、版本和发起时间校验。用两个连接重复同一同步点，验收为一次提交、一次明确版本冲突、零 `40P01`。同时覆盖两个会话并行和同会话软删竞争，确保已回滚的结果不发布。
2. **补齐数据版本。** 同时准备东方财富报价成功样本、跨公司行动区间的复权样本，以及正式披露与 Tushare 对照的半年报和年报。记录证券、期间、披露和修订时间，分别验收 PE/ROE 等口径。
3. **并行开始 R8 样本。** 固定独立的投研准确性与安全测试集。数据库和供应商补证进入同一候选验收，下一轮先确认 R7-01 关闭，再核对 R8 的指标、缺失数据和注入样本。

可将对照中编译为 `FOR NO KEY UPDATE` 的 SQLAlchemy 写法用于受测的会话锁调用点。

```python
stmt = stmt.with_for_update(key_share=True).execution_options(populate_existing=True)
```

## 6. 验证与当前范围

| 项目 | 结果 |
|---|---|
| 文件指纹 | 开发报告 8 项均匹配。 |
| 后端 | 47 个文件，929 项通过，含新增 40 项。 |
| 前端 | 8 个文件、110 项通过，生产构建通过。Vite CJS 和大包提示仍在。 |
| 迁移 | 单一 head `u9v0w1x2y3z4`。离线 SQL 与隔离最小数据库升降级均实测通过。 |
| 工作树 | `git diff --check` 通过。新增复评和复现记录，业务代码及现有数据库未改动。 |

当前限于人工核对的个人研究。默认多 Agent 辩论、投票及交易执行在本轮为 N/A，原因是验收范围是默认研究问答。对外投研和自动决策等待并发修复、数据版本及后续放行关口。 [复现与验证清单](/Users/kaffy/Documents/TradingAgents/docs/reviews/chatbot_review_2026-11-07_r7_reproductions.json)
