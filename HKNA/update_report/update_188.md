---
目前完成的工作汇总：

已完成

1. **R4-01 财报类型和期末一致**
   - 主 Chat 与财报 Copilot 共用报告期解析。半年报、半年度报告及 Q2 在选库时约束报告类型及 6 月 30 日期末，支持数据库里的 `semi` 和 `semi_annual` 两种编码。指定报告 ID、缓存命中和数据库返回值也要符合期间。找不到对应报告时返回不可用。
   - 用同年年报及半年报验证，传给实际 RAG 检索的 ID 是半年报 ID。Q2 用于定位半年报，财报生成提示区分半年累计、期末和第二季度单季口径。 [报告期解析](../../backend/app/services/report_period.py) · [报告选择](../../backend/app/agent/report_context.py)

2. **R4-02 区间收益绑定两端日期与收盘价**
   - K 线使用原始首末记录，校验观察时间、顺序和端点价格后计算收益。任一端缺价、非正、非有限或为布尔值时返回不可用。事实目录会根据两端价格重算收益，并核对期末时间和工具数值。
   - 可回放证据保留起止时间及两笔收盘价。回归覆盖缺失末根、负价、零、布尔值、NaN、无穷、重复日期及工具结果不一致。 [区间计算](../../backend/app/services/kline_interval.py) · [事实目录](../../backend/app/agents/grounded_financial_answer.py)

3. **R4-03 独立问财报核对问题与 URL 标的**
   - 问题里的裸六位证券代码与完整代码均参与冲突检查。遇到冲突返回 HTTP 422 和 `REPORT_SECURITY_CONFLICT`，生成调用数为零。带标签的报告 ID、带单位的金额和百分比保留原用途。 [问财报入口](../../backend/app/routers/report_chat.py)

4. **R4-04 历史估值覆盖裸年份**
   - 主 Chat 和 EOD 处理器共用历史时点门禁。裸年份、中英文表达、带空格的完整日期和季度估值都在查询最新快照前返回历史数据不可用。明确查询某期财报 ROE 时走报告链。 [时点门禁](../../backend/app/services/research_availability.py)

5. **R4-05 报价保留观察时间、币种和缓存状态**
   - 行情适配保留缓存和过期标志。只有具备有效观察时间的报价可展示数值。过期报价显示为历史缓存，正文、卡片及证据保留时点和状态。金额显示来源币种。
   - 历史卡片缺少观察时间时隐藏旧价格和涨跌幅。当前缺时间字段的供应商响应会降级为不可用，真实报价覆盖率需用供应商样本验收。 [行情校验与格式化](../../backend/app/services/market_data_provenance.py) · [行情卡片](../../frontend/src/components/chat/ChatResultCard.vue)

```mermaid
flowchart LR
    Q[用户问题] --> S[核对证券及时间意图]
    S -->|财报期间| R[按报告类型和期末选择文档]
    R --> E[检索该份报告]
    S -->|历史估值| N[返回数据不可用]
    S -->|行情| M[检查观察时间与缓存状态]
    M --> K[按日期和价格校验 K 线端点]
    E --> P[发布经检查的结果]
    K --> P
```

验证结果

- 47 个后端相关测试文件共 **907 项通过**。其中 25 项 R4 回归覆盖五项反例及相关边界。 [R4 后端回归](../../backend/tests/test_chat_review_r4.py)
- 8 个前端相关测试文件共 **110 项通过**。生产构建通过，仍有 Vite CJS 和大包体积提示。 [报价卡片回归](../../frontend/src/tests/chatR4QuoteCard.test.js)
- Alembic 单一迁移头为 `u9v0w1x2y3z4`。离线升级和降级 SQL 通过，`git diff --check` 通过。
- 真实 Redis 双进程准入已有第四轮复评的独立验证。当前环境缺少隔离 PostgreSQL 实例，真实事务、触发器及跨账号回放继续待验。行情与报告覆盖使用测试替身。 [复评验证清单](../../docs/reviews/chatbot_review_2026-11-07_r4_reproductions.json)

---
下一步：你需要操作

第一步：运行 `backend/.venv/bin/python -m pytest -q backend/tests/test_chat_review_r4.py`，前端运行 `cd frontend && npm test -- src/tests/chatR4QuoteCard.test.js`。

第二步：在隔离 PostgreSQL 实例核对 `.venv/bin/alembic heads`，验证同会话并发写入、跨账号回放、快照更新拒绝和删除级联。

第三步：用真实供应商样本核对观察时间和缓存时效、行情复权版本及财报期间口径，再进行对外投研和自动决策验收。
