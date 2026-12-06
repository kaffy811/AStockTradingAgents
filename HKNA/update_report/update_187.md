---
目前完成的工作汇总：

已完成

1. **R3-01 保留证券交易所后缀**
   - 主 Chat 用证券主数据确认完整代码。显式后缀不匹配或无法确认时先澄清，行情、K 线和财报查询调用数为零。确认的代码会传给通用研究工具和 Tushare EOD。独立问财报也核对 URL 与提问中的显式代码，失败返回 HTTP 422，成功时保留代码到财报选择与缓存。
   - 北交所等未验证传输支持的标的，在通用报价和 K 线入口返回数据不可用。EOD 和财报各自使用支持完整代码的入口。 [主 Chat](../../backend/app/agents/chat_orchestrator.py:1918) · [问财报入口](../../backend/app/routers/report_chat.py:277)

2. **R3-02 校验行情来源后再构建事实**
   - 行情工具和事实目录共用证券、币种与时间检查，分别保留请求代码、来源证券、供应商和可用时间信息。证据包保留复权请求口径。错股、错币种和未来数据不会生成行情卡片、正文事实或可回放证据。
   - 只有受支持的 A 股报价适配器能依据其接口口径补足人民币单位。缺少币种证明的港股报价不展示价格。K 线的复权请求参数仅表示请求口径，供应商实际调整因子和历史版本仍需样本验证。 [来源校验](../../backend/app/services/market_data_provenance.py:26) · [事实目录](../../backend/app/agents/grounded_financial_answer.py)

3. **R3-03 区分历史估值与已披露报告期**
   - 历史日期配合 PE、PB、ROE 等指标时，先判定数据能力，缺少历史版本时返回 `HISTORICAL_POINT_IN_TIME_UNAVAILABLE`，最新快照调用数为零。明确指定年报、半年报等报告期的指标问题进入财报解释。覆盖中文日期、分隔日期、紧凑日期及年末表达。 [时点判定](../../backend/app/services/research_availability.py:44)

4. **R3-04 双标的盘后行情先澄清**
   - 单次 EOD 只支持一只证券。多标的保留已核验的提及列表，未确认的代码提示核对，澄清轮不切换当前证券。下一轮直接使用“它”仍会请求确认。 [EOD 分流](../../backend/app/agents/chat_orchestrator.py:1271) · [上下文增量](../../backend/app/agents/chat_context_delta.py:38)

5. **R3-05 工具进度与结果发布分离**
   - 工具执行事件只保留工具标识、状态、耗时和必要的执行元数据。原始工具摘要留在内部，公开数值通过事实目录渲染，或由经过验证的卡片在提交后发布。前端进度面板也屏蔽旧格式里的行情摘要。
   - 用实际后端 SSE 和同一份前端夹具验证未来报价及提交失败。前端测试贯通 SSE 解析、reducer 和 Vue 面板渲染。 [SSE 投影](../../backend/app/agents/chat_streaming.py:378) · [前端回归](../../frontend/src/tests/chatR3ToolProgress.test.js)

```mermaid
flowchart LR
    U[Chat 请求] --> T[识别历史时点和报告期]
    T --> I[确认证券与交易所]
    I -->|不明确或 EOD 多标的| C[澄清]
    I -->|标的明确| S[行情或报告数据]
    S --> V[核对来源身份、币种和可得时间]
    S --> P[工具状态事件]
    V --> F[事实与证据]
    F --> D[提交助手消息及上下文]
    D --> A[正文与行情卡片]
```

验证结果

- 后端 46 个相关测试文件 **882 项通过**。其中 24 项 R3 回归覆盖本轮五个反例，以及有效后缀、来源缺字段、行情时间和异常提交。 [后端回归](../../backend/tests/test_chat_review_r3.py)
- 前端 7 个相关测试文件 **108 项通过**，生产构建通过。构建仍有 Vite CJS 和大包体积提示。
- 隔离 Redis 以私有 Unix 套接字运行。两个独立测试进程验证全局并发拒绝、请求取消后释放租约以及小时配额。
- Alembic 单一迁移头为 `u9v0w1x2y3z4`，离线升级和降级 SQL 通过，`git diff --check` 通过。代码在 `release/demo-staging@e457475` 的当前工作树验证。
- PostgreSQL 行锁、不可变触发器及跨账号回放仍需在真实隔离数据库验收。供应商实盘样本、历史复权版本、线上可选运行模式和真实浏览器整页流程仍待验。

---
下一步：你需要操作

第一步：运行 `backend/.venv/bin/python -m pytest -q backend/tests/test_chat_review_r3.py`，再用 `cd frontend && npm test -- src/tests/chatR3ToolProgress.test.js` 复查关键反例。

第二步：在隔离 PostgreSQL 实例核对 `cd backend && .venv/bin/alembic heads` 与目标库 revision。验证事务、跨账号回放和快照更新拒绝。升级目标是 `u9v0w1x2y3z4`。

第三步：用供应商样本对照完整代码、报价币种、可得时间和调整因子。历史数据版本通过验收后，再评估是否开放历史时点估值。
