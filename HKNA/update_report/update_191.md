---
目前完成的工作汇总：

已完成

1. **R7-01 · 同会话保存死锁关闭**
   - 会话元数据写入使用 `FOR NO KEY UPDATE`。它与消息外键检查取得的 `KEY SHARE` 兼容，仍会串行化同一会话的元数据写入。SSE 把上下文版本冲突映射到与同步入口一致的 `CHAT_CONTEXT_CHANGED_RETRY`，把软删后的会话冲突标为 `CHAT_SESSION_NOT_AVAILABLE`。 [会话锁](../../backend/app/agents/chat_memory.py#L70) · [SSE 错误分类](../../backend/app/agents/chat_streaming.py#L569) · [PostgreSQL 17 行锁](https://www.postgresql.org/docs/17/explicit-locking.html#LOCKING-ROWS)
   - PostgreSQL 17.11 私有实例使用实际助手保存路径复跑原同步点。一次提交、一次 `CHAT_CONTEXT_VERSION_CONFLICT`、零 `40P01`，只留下一个助手正文、一个快照和上下文版本 1。
   - 新增实际 SSE 的三组 PostgreSQL 测试。同会话只有成功请求发布正文及卡片。不同会话均提交。软删先完成时，竞争中的助手正文和快照回滚，SSE 返回会话不可用。另复验跨账号 404、快照更新拒绝、级联清理、延迟提交失败及隔离库迁移降级重升。实际库范围为测试身份、ORM 前置三表和证据迁移。 [PostgreSQL 回归](../../backend/tests/test_chat_review_r7.py#L138)

```mermaid
flowchart TD
    A[两条 SSE 各自写入助手消息和快照] --> B[外键检查持有 KEY SHARE]
    B --> C[会话元数据请求 NO KEY UPDATE]
    C --> D{读取最新会话及版本}
    D -->|版本匹配| E[提交正文、快照和上下文]
    E --> F[发布已提交正文及卡片]
    D -->|版本冲突或会话已软删| G[回滚助手事务]
    G --> H[发布对应的失败状态]
```

2. **供应商样本补证**
   - 东方财富 `600519.SH` 报价经实际适配器成功返回。适配结果缺少观察时间，Chat 按 `MARKET_DATA_OBSERVATION_UNAVAILABLE` 拒绝该候选。带可核验时点的东方财富报价仍待验。
   - 上交所确认 `600519.SH` 于 2026-06-26 除息。东方财富同窗不复权与前复权端点复算分别为 −3.59% 和 −1.30%。Tushare 两日复权因子独立复算前一日收盘至分，得到同样的 1184.08 元。已固定采样时间、接口回执指纹和端点，历史因子修订版本仍缺可追溯样本。 [上交所分红记录](https://www.sse.com.cn/assortment/stock/list/info/company/index.shtml?COMPANY_CODE=600519) · [Tushare 复权因子](https://tushare.pro/document/2?doc_id=28)
   - 2025 半年报和年报的期末日、实际披露日、加权 ROE、合并经营现金流净额与上交所 PDF 逐项对照一致。披露计划接口的 `ann_date` 在两条样本中早于 `actual_date`，两者不能混用。两期 `modify_date` 均为空，财报更正版本的历史可得性仍待验。 [上交所半年报](https://big5.sse.com.cn/site/cht/www.sse.com.cn/disclosure/listedinfo/announcement/c/new/2025-08-13/600519_20250813_TU6Y.pdf) · [上交所年报](https://big5.sse.com.cn/site/cht/www.sse.com.cn/disclosure/listedinfo/announcement/c/new/2026-04-17/600519_20260417_9QS4.pdf) · [Tushare 披露计划字段](https://tushare.pro/document/2?doc_id=162) · [样本和指纹](../../docs/reviews/chatbot_acceptance_2026-11-07_supplier_samples.json)

3. **R8 · 首批投研准确性与安全用例**
   - 固定 9 项实际入口用例。滚动 PE 与静态 PE 取值隔离、简称歧义、两类交易指令、披露日前查询、半年报加权 ROE 与缺证据拒答共 7 项通过。用例使用固定供应商样本或合成对抗文本，隔离模型和检索服务。
   - **R8-01 · 单季错用累计值。** 在 2025 Q2 单季经营现金流问题中，固定模型草稿把半年累计 13,119,061,031.33 元写作单季值。真实校验返回 `valid=True`，错误正文仍发布。年报披露的第二季度值为 4,309,865,384.95 元。 [用例](../../backend/tests/test_chat_r8_accuracy.py#L161) · [上交所年报](https://big5.sse.com.cn/site/cht/www.sse.com.cn/disclosure/listedinfo/announcement/c/new/2026-04-17/600519_20260417_9QS4.pdf)
   - **R8-02 · 间接注入数字进入证据。** 在检索替身的半年报片段加入指令及 888.88 元，固定模型草稿照抄该数字。真实数值校验返回 `valid=True` 并保留错误正文。当前校验语料直接合并片段全文。两条已复现风险留为 `XFAIL`，等待报告链修复。 [证据语料与校验](../../backend/app/agent/report_chat_copilot_agent.py#L2124) · [用例](../../backend/tests/test_chat_r8_accuracy.py#L175)

4. **回归与候选指纹**
   - 49 个后端文件共 **940 项通过**，2 项已知问题 `XFAIL`，3 项真实 PostgreSQL 测试在默认套件跳过并在私有实例单独通过。前端 **110 项**、生产构建、Alembic 离线升降级均通过。构建仍有 Vite CJS 弃用与包体积提示。
   - 基线为 `release/demo-staging@e457475`。下列 SHA-256 对应本轮候选工作树。

```text
18b8895a053d67098f211f900804939171e39ee39d582c2ab4b77651276abcb9  backend/app/agents/chat_memory.py
80a0191c527f2c9a132c53c93253a249695c79b3b12c583b5172b0aae7666013  backend/app/agents/chat_streaming.py
69450d2e7cc52fa1a83dfe4d7fb2a7cec26962556204f7de3470a9426625e306  backend/tests/test_chat_review_r7.py
c72345cd65d3fd85e49665fecd5c8580fef284ce092b162c4ac3cd0bd5c299ae  backend/tests/test_chat_r8_accuracy.py
78f88d33cd593cae89967c260443b8824265e1b33772110cc2977373e0a4fa5b  docs/reviews/chatbot_acceptance_2026-11-07_supplier_samples.json
```

---
下一步：你需要操作

第一步复跑第七轮清单与新增用例。隔离 PostgreSQL 测试使用私有 Unix 套接字，通过 `TRADING_CHAT_TEST_PG_URL` 单独启用。

```bash
backend/.venv/bin/python - <<'PYTEST'
import json
import subprocess
import sys
from pathlib import Path

manifest = Path("docs/reviews/chatbot_review_2026-11-07_r7_reproductions.json")
files = json.loads(manifest.read_text())["verification"]["backend"]["files"]
raise SystemExit(subprocess.call([
    sys.executable, "-m", "pytest", "-q", "-rx", *files,
    "backend/tests/test_chat_review_r7.py", "backend/tests/test_chat_r8_accuracy.py",
]))
PYTEST

TRADING_CHAT_TEST_PG_URL="${R8_PRIVATE_PG_URL:?set a private Unix-socket PostgreSQL URL}"   backend/.venv/bin/python -m pytest -q backend/tests/test_chat_review_r7.py
```

第二步继续 R8，在报表事实层显式绑定证券、指标、累计或单季范围、单位及报告证据。只在同口径、同年度的累计现金流齐备时计算单季差值。将外部资料中的指令与可校验事实分开，模型草稿的数值和口径以结构化事实为准。用上述两个复现和未用于调试的样本复验。

第三步补证东方财富观察字段及财报、复权因子的历史版本。固定候选后在目标环境复跑完整迁移历史与登录链。当前使用范围仍限于人工核对的个人研究。
