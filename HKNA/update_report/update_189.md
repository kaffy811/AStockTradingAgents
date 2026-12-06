---
目前完成的工作汇总：

已完成

1. **R5-01 · 财报 Copilot 按明确期间检索（P0）**
   - 明确文本年份与 API 允许年份一致时，以文本年份选库。没有唯一期间且只提供多个年份时，要求指定报告。明确报告 ID 可在允许年份内锁定一份文档，报告期、类型及 ID 均参与缓存复核。
   - 原反例中 `[2024, 2023]` 选择了 2024 年报告。现在两种数组顺序均选择 2023 年半年报，SQL 约束为 2023 年及 `2023-06-30`。交换顺序复用通过复核的选择缓存，冲突组合的 RAG 调用数为 0。 [报告期解析](../../backend/app/services/report_period.py#L52) · [选择缓存](../../backend/app/agent/report_chat_copilot_agent.py#L1303)

2. **R5-02 · 历史收盘、K 线和追问的数据能力检查（P1）**
   - 主 Chat 和独立 FinancialAgent 在数据工具调用前识别历史行情请求。对会话内连续的市场数据追问，用用户最近的明确问题判断时间范围。显式“最新”切回当前窗口，财报期间保留报告检索路径。
   - 原反例曾调用最新 EOD 或默认 K 线。历史收盘、裸年份 K 线、估值及继承时点的追问现返回 `HISTORICAL_POINT_IN_TIME_UNAVAILABLE`，EOD 和 K 线调用数为 0。当前行情、近 20 日走势和明确财报期保留正例。 [时点检查](../../backend/app/services/research_availability.py#L81) · [追问检查](../../backend/app/agents/chat_orchestrator.py#L2015)

3. **R5-03 · Chat 报价通过溯源校验后才被接纳（P1）**
   - Chat 报价用同一个校验器检查 Redis、内存、供应商和过期缓存中的证券身份、币种及观察时间。候选不合格时继续尝试备选，缓存回填和报价写入发生在验收通过之后。工具发布前再次校验。
   - 原反例中东方财富无观察时间，新浪调用数为 0。现在新浪收到一次请求，提供带观察时间的替代样本，正文和卡片取该样本。有效缓存保留原观察时间和缓存状态，无合格报价时不显示报价数值。普通行情调用继续使用原来的回退策略。 [缓存校验](../../backend/app/services/stock_cache_service.py#L97) · [候选回退](../../backend/app/services/stock_data_service.py#L182) · [报价契约](../../backend/app/services/market_data_provenance.py#L106)

4. **R5-04 · 异动正文、卡片和回放共用核验事实（P1）**
   - 异动入口和直接回退入口复用通用研究事实目录。用核验后的报价生成正文和卡片，用区间事实展示收益并保存两端收盘价、日期、来源和复权请求。SSE 沿用助手消息与证据共同提交后再发布的顺序。
   - 原样本收盘价 100 和 110 在两条路径均产生 10.00% 及可复算证据。负收盘价不会进入正文或快照。替代事务验证了提交失败时 SSE 无异动正文及卡片，回放测试核对了消息与会话的所有者过滤和证据哈希。 [异动事实构建](../../backend/app/agents/chat_skills/stock_anomaly_skill.py#L102) · [回放与提交测试](../../backend/tests/test_chat_review_r5.py#L320)

```mermaid
flowchart TD
    A[异动问句] --> B[核对证券与时点]
    B --> C[报价候选溯源校验]
    B --> D[核对 K 线首末价格及时间]
    C --> E[通用金融事实目录]
    D --> E
    E --> F[异动正文和报价卡片]
    E --> G[证据快照]
    F --> H[与快照共同提交]
    G --> H
    H --> I[发布 SSE]
    H --> J[按所有者与哈希核验回放]
```

5. **本轮验证**
   - 后端按第五轮清单的 45 个文件加本轮回归文件执行，**46 个文件、889 项通过**。本轮新增 **30 项**用例。供应商、检索、模型和事务测试使用替代边界。 [新增回归](../../backend/tests/test_chat_review_r5.py) · [第五轮复现清单](../../docs/reviews/chatbot_review_2026-11-07_r5_reproductions.json)
   - 前端清单的 8 个文件共 **110 项通过**，生产构建通过。构建保留 Vite CJS 弃用和大包提示。
   - Alembic 唯一 head 为 `u9v0w1x2y3z4`，与前序版本的离线 SQL 升降级通过。真实 PostgreSQL 并发、触发器与跨账号隔离，以及供应商生产样本留在 R7 验收。当前本机缺少 PostgreSQL 命令，Docker daemon 不可达。
   - 基线为 `release/demo-staging@e457475`，以下指纹对应本轮验收的工作树文件。

```text
4153eaae780070b991dd7042f275a17e5d8fa85064f46c75c56eb8de4275479c  backend/app/services/report_period.py
2788c181990aaafb54a6abff82c4791f30e2118e6389a696d2d1eb6310491819  backend/app/agent/report_context.py
93ce40aabc419f1e402e0e26170780df8fb6d33fc83e14b39abac7f1b82ec2ef  backend/app/agent/report_chat_copilot_agent.py
7a3f1470e98bb5b30ac213b72f0c5119a43764ddb4c7aff31afe12945886236e  backend/app/services/research_availability.py
edf2666b8986583dc96f86b5065b012cc097694bd3d78fdc45b0d1e0e10fd00d  backend/app/agents/chat_orchestrator.py
21021b3c00c841c85bc78ec5713b78c6a4c8b2dc5a5891041bc25b420f71ea8e  backend/app/agents/financial_agent.py
96a75d5bca7006d358e697c83faa358f78e849dc679319b3e9c9368867580123  backend/app/services/market_data_provenance.py
72d10969d1ffc8b9c52c909601b8b098bc6809e63bf00c231add7237f1101daa  backend/app/services/stock_cache_service.py
2ea9ce731c2f9b36ccc0c198d0f61a8c2feac86696101e88004018b78ce169b4  backend/app/services/stock_data_service.py
40dff70febf00ea49c8f0f28d02173932eae854b1a6dab73d84933c5105b9f63  backend/app/agents/chat_tools/stock_tools.py
13e352554f86d88148a1dcb2799c861fc6c8d226a66b374bde44b47378176480  backend/app/agents/grounded_financial_answer.py
e2b9f57fa965d3cc1caba09727659539ba4d0ed316eb4b99eac76868f07dc7c9  backend/app/agents/chat_skills/stock_anomaly_skill.py
4b2596925a1d07e1e61e6eb806b8a948842f7591f5b631a04f5a787a19585a4f  backend/tests/test_chat_review_r2.py
ccd9a07cf35b9a20b8c1906160e501b453bc7c1e731bae6e416a4111270b1dbc  backend/tests/test_chat_review_r3.py
016755d43ee115d5e57b8b88dfd710ad4a933e1955af2f10e3f6d9027a8f9245  backend/tests/test_chat_review_r4.py
51a278bb217d42d54840067cf1de0053e4245262119aab0b3b8634a9c5802b0f  backend/tests/test_chat_review_r5.py
```

---
下一步：你需要操作

第一步运行以下命令复验第五轮清单加本轮新增用例。

```bash
backend/.venv/bin/python - <<'PY'
import json
import subprocess
import sys
from pathlib import Path

manifest = Path("docs/reviews/chatbot_review_2026-11-07_r5_reproductions.json")
files = json.loads(manifest.read_text())["verification"]["backend"]["files"]
raise SystemExit(subprocess.call([
    sys.executable, "-m", "pytest", "-q", *files, "backend/tests/test_chat_review_r5.py",
    "--disable-warnings", "--tb=short",
]))
PY

(cd frontend && npm test -- src/tests/chatReducer.test.js src/tests/chatStreamingFix.test.js \
  src/tests/chatEventNormalizer.test.js src/tests/chatP168Clarification.test.js \
  src/tests/chatStabilityFixes.test.js src/tests/chatR2AnswerProtocol.test.js \
  src/tests/chatR3ToolProgress.test.js src/tests/chatR4QuoteCard.test.js)
(cd frontend && npm run build)
(cd backend && .venv/bin/alembic heads \
  && .venv/bin/alembic upgrade t8u9v0w1x2y3:u9v0w1x2y3z4 --sql \
  && .venv/bin/alembic downgrade u9v0w1x2y3z4:t8u9v0w1x2y3 --sql)
```

第二步按第五轮报告的 R7 关口，用隔离 PostgreSQL 实测并发提交、回滚、跨账号回放、快照更新拒绝和删除级联。用具名供应商样本核对观察时间、币种、缓存状态、K 线复权及财报披露版本。当前验收仍限于人工核对的个人研究。 [R7 验收范围](../../docs/reviews/chatbot_review_2026-11-07_r5.md#7-第六至十轮收尾与放行)
