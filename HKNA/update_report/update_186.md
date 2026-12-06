---
目前完成的工作汇总：

已完成

1. **R2-01：通用研究回答的数值证据绑定。**
   - 在 [事实与断言契约](../../backend/app/agents/grounded_financial_answer.py:130) 中校验证据 ID、证券、指标、期间、单位、数值。模型只能选择本轮结构化事实与固定风险提示，服务端生成正文。非法 JSON、外部证据、自由文案和字段不一致的断言均不能发布；没有事实时跳过模型调用。
   - 覆盖报告的“九十九亿”“三成”“两成”“二十％”“twenty percent”“翻番”及非数值公司事实扩写。此契约用于通用研究链；专用财报解释仍有独立的财报证据与审查链。

2. **R2-02：统一会话上下文提交。**
   - [统一收尾](../../backend/app/agents/chat_orchestrator.py:1787) 接收 EOD、公告、PDF、技能和分层运行时的结果，并生成 [ContextDelta](../../backend/app/agents/chat_context_delta.py:38)。当前有效证券与提及的证券分开保存；未确认、失败或多标的歧义的轮次不覆盖有效证券，后续指代需要澄清。切换证券清除旧报告上下文。
   - [提交时](../../backend/app/agents/chat_memory.py:139) 校验归属、会话版本与请求时间，拒绝迟到的旧结果。同步和 SSE 都在助手消息事务中保存上下文。回归从宁德时代技能切到贵州茅台的 EOD、公告或 PDF，再问“它为什么涨”，核验实际工具参数为 `600519`。

3. **R2-03：财报生成统一成本门禁。**
   - 独立问财报 API 与主 Chat 的财报解释技能调用同一 [生成服务](../../backend/app/services/report_generation_budget.py:109)，按认证用户计数。Redis Lua 使用原子租约约束每用户及全局并发，并限制全局一小时准入量；额度不足或 Redis 不可用时不调用报告 Agent。
   - 默认全局并发 12、单用户并发 2、全局每小时准入 400，均可配置。请求完成、异常或取消后释放并发名额，租约有 TTL。小时配额按准入请求计数；本次未实现按模型 token 或金额结算。

4. **R2-04：修复行情模板与缺值。**
   - [异动分析](../../backend/app/agents/chat_skills/stock_anomaly_skill.py:112) 删除无条件“短期涨幅较大”判断；风险问答不再用单一区间收益率判断波动正常。行情缺失保留缺失状态，不填成零涨跌幅。

5. **R2-05：分析时点与资料可得性。**
   - [EOD](../../backend/app/services/tushare_eod_gateway.py:76) 按观测日期和披露／版本可得时间筛选可见记录，日期精度只有天时使用该市场日末，冲突版本不能任取一条。财务事实保留报告期和可得时间。
   - [RAG 审查](../../backend/app/agents/chat_rag/review_agents.py:170)、通用研究与财报合成在使用前排除可识别的未来资料。对识别出的历史时点决策或回测请求，在访问最新数据前返回 `HISTORICAL_POINT_IN_TIME_UNAVAILABLE`。按报告期定位已披露文档仍可使用。真实供应商的完整修订历史、行情复权基准和历史时点数据集尚未验收，当前版本不开放历史决策研究。

6. **R2-06：数值证据快照与回放。**
   - [保存助手消息](../../backend/app/services/chat_service.py:519) 时，同事务写入经核验的 EOD 事实、单位与转换规则、数值校验记录，或通用研究事实目录。快照分别计算证据和正文的 SHA-256；消息保留证据可用标志，不写入模型草稿、提示词和完整工具响应。
   - 新增 [回放 API](../../backend/app/routers/chat.py:158)：`GET /chat/sessions/{session_id}/messages/{message_id}/evidence`。按会话与消息归属校验，禁止缓存，读取时重新验哈希，不重新请求供应商。迁移 `u9v0w1x2y3z4` 拒绝更新已有快照，消息删除时级联清理。旧消息没有回填，当前快照范围不包含完整财报原文或供应商历史数据库。

7. **R2-07/08：发布顺序、超时与取消。**
   - [SSE](../../backend/app/agents/chat_streaming.py:449) 先提交正文、证据和上下文，再发送 `answer_delta → final_answer → answer_completed`。提交失败不发送原正文。[前端](../../frontend/src/utils/chatReducer.js:264) 忽略权威全文之后的重复增量，新旧序列共用同一组契约数据验证。
   - [请求时间预算](../../backend/app/core/request_deadline.py:21) 用单调时钟限制嵌套步骤。DeepSeek [流式调用与降级](../../backend/app/llm/deepseek_client.py:289) 使用原生异步接口；取消会关闭 SDK 流和客户端。行情等现有同步供应商的线程调用仍需要独立的供应商超时与真实并发验证。

```mermaid
flowchart LR
    Q[认证请求与时间预算] --> R[解析证券和研究时点]
    R -->|当前研究| T[取数与可得性过滤]
    R -->|历史决策未支持| D[返回数据限制]
    R -->|财报生成| B[认证用户配额与 Redis 租约]
    B --> T
    B -->|拒绝准入| D
    T --> V[绑定事实或审查报告证据]
    V --> C[提交助手消息、证据与会话上下文]
    D --> C
    C -->|提交成功| S[发布正文与完成事件]
    C -->|提交失败| E[安全错误响应]
```

验证结果：

- 后端 45 个相关测试文件，共 **834 项通过**；含 [R2 回归](../../backend/tests/test_chat_review_r2.py)，覆盖输入反例、跨路由工具参数、两入口成本拒绝、时间边界、快照验哈希、提交失败和断线。
- 前端 6 个相关测试文件，共 **107 项通过**；`npm run build` 成功，仍有 Vite CJS 和现有大包体积警告。
- `git diff --check` 通过。Alembic 单一头为 `u9v0w1x2y3z4`，离线升、降级 SQL 均成功生成。工作基线为 `release/demo-staging@e457475` 及已有未提交改动。
- 未部署，也未应用数据库迁移。当前沙箱阻止本地 Redis 绑定套接字；分布式门禁通过 mock 测试，实际 Redis Lua、PostgreSQL 行锁和触发器，以及真实供应商与模型行为均待在隔离环境验收。

---
下一步：你需要操作

第一步：在隔离验证环境复跑 `backend/.venv/bin/python -m pytest -q backend/tests/test_chat_review_r2.py`；用 `cd frontend && npm test -- src/tests/chatR2AnswerProtocol.test.js` 复跑浏览器端协议。

第二步：在隔离 PostgreSQL 和 Redis 中核对 `cd backend && .venv/bin/alembic heads`；数据库确认指向验证环境后执行 `.venv/bin/alembic upgrade u9v0w1x2y3z4`。迁移应先于应用上线。用两个进程验证并发预算、同一会话竞争提交、历史快照回放和其他账号返回 404。验证环境保留 `ENABLE_REPORT_CHAT_RATE_LIMIT=true`。

第三步：接入可验证的披露修订历史、交易日历和复权版本后，再按“当时可知”样本复测并评估开放历史决策问答。保持当前拒绝策略，直至数据可得性验收完成。
