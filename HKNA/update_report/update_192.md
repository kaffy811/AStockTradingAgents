---
目前完成的工作汇总：

已完成

1. **R8-03 · 在共用出口阻断未核验财务断言**
   - 独立问财报和主 Chat 共用 Copilot 发布函数。模型输出只允许选择事实 ID，代码渲染正文、数据限制与引用。未知 ID、自由文本、空证据和模型超时分别进入可核验事实降级或缺失结果。
   - 有正常检索但草稿声称 888.88 元的原反例中，独立 API、主 Chat SSE、持久化参数和证据快照均无该金额。通过同一结果路径保留真实累计现金流，模型原文及附带字段未获发布资格。 [发布函数](../../backend/app/services/report_fact_publication.py#L421) · [实际 API 和 SSE 回归](../../backend/tests/test_chat_review_r8.py#L223)

2. **R8-01 · 按财务口径绑定事实**
   - 每条事实记录证券、指标、开始与结束日期、累计或单季、合并范围、币种、单位和证据。只接纳所选正式报告中有明确期间和单位的结构化行，证据记录报告 ID、原值、单位、片段位置、页码及官方链接。来源冲突、范围歧义、截断数字和不支持的指标按缺证据处理。
   - 半年累计可用于明确询问累计的请求。Q2 单季采用正式分季度表中的单季值，或由同一证券和年度的合并半年累计减合并一季度累计，保留两个证据操作数。本轮具名样本的两条路径均得出 4,309,865,384.95 元。既有归母净利润占营业收入的确定性派生也绑定了同口径操作数。
   - 原有半年度错标单季、不同指标串用、错误单位和年份冒充金额的用例通过。新增累计划分、同口径冲突和标题与期间冲突用例。 [事实提取和请求范围](../../backend/app/services/report_fact_publication.py#L235) · [Q2 两条正例](../../backend/tests/test_chat_review_r8.py#L128)

3. **R8-02 · 隔离检索指令和缓存正文**
   - 模型输入仅包含当前问句和核验后的事实目录。原始片段不会成为模型输出的数值许可。识别到指令的片段被排除，证据展开使用确定性生成的字段摘录。用含注入片段且有合法备选事实的样本验证了真实超时分支。
   - 答案缓存版本升级，只写事实 ID。读回时按当前目录重建，忽略缓存中的正文、引用与数据限制。旧证据缓存版本失效，旧答案缓存、伪造当前版本 ID，以及正确 ID 携带伪造正文均有回归。会话记忆只写入完成且已发布的答案。 [缓存版本](../../backend/app/agent/report_chat_cache.py#L72) · [回灌回归](../../backend/tests/test_chat_review_r8.py#L83) · [超时回归](../../backend/tests/test_chat_r8_accuracy.py)

```mermaid
flowchart TD
    A[独立问财报或主 Chat] --> B[锁定证券、报告和披露时间]
    B --> C[从有来源的结构化行提取事实]
    C --> D[按所问指标、期间、口径和单位筛选]
    D --> E[模型或缓存选择事实 ID]
    E --> F{ID 是否与当前事实目录匹配}
    F -->|是| G[确定性渲染]
    F -->|否或超时| H[仅渲染可核验事实或说明缺失]
    G --> I[API 或提交后的 SSE 与证据快照]
    H --> I
```

4. **验证与候选边界**
   - 扩展后端套件覆盖 **54 个文件，1,049 项通过、4 项按环境跳过**。上一轮的 2 项 XFAIL 已改成正常断言并通过。另在私有 PostgreSQL 17.11 跑过 R7 和 R8 两组共 31 项，其中 4 项使用真实数据库，覆盖旧并发路径和新增财报事实快照的写入、归属及回放。临时实例已清理。
   - 前端 8 个文件共 **110 项通过**，生产构建通过。Alembic 唯一 head 为 `u9v0w1x2y3z4`，证据迁移的离线升降级通过。
   - 本轮用固定草稿和替代检索验证发布逻辑。可发布范围限于能解析出明确口径、来源和披露时间的字段，无法绑定的财报表格及定性问答会返回证据不足。真实模型对抗、目标环境浏览器、历史修订版本和东方财富报价观察时间仍待验。当前验收范围限于人工核对的个人研究。
   - 工作树基线为 `release/demo-staging@e457475`。以下指纹为 2026-11-08 的候选代码与回归。

```text
472f5e558fc4f345fc204d0fdbebc3371994e1d2cea305fbcc4e07ce458fd4b9  backend/app/agent/report_chat_copilot_agent.py
a295ae0c75ad9fc5ec95a709f2ceb0cd86acfe802f705745ecdb7e41f6666a26  backend/app/agent/report_chat_cache.py
15f5db23f07a462aeda0e03276b714ce20f0faaf15e6da94cedcc14f20d12b49  backend/app/services/report_fact_publication.py
7606cabe5504ef4e3aca744b629add8683c849d81e8e1d5764446cf628a457e5  backend/app/services/report_financial_table_extractor_tool.py
7389b4789a2584a1fc630d94bc13afa3c3d8d81f9c617a121c0b675ad8aa1dc2  backend/app/services/report_derived_fact_service.py
216246faad81116ffae6e7890af76af59b4bd7d29ce9f81407b8acc6f98c334b  backend/app/services/report_period.py
2cee4e9c76631ac687f15ed9f41b0a70fea122a7dbc0ab801db7144daeb35267  backend/app/services/research_availability.py
6938658e2647a311ee85c558f744198fbbdc9bc660f1ec69841122af1d286704  backend/app/services/chat_evidence.py
4a9642403a1d7d3688c593e60d672056581eacdf73bc3d524b27ced3748acd62  backend/app/agents/chat_skills/report_explanation_skill.py
7107067fa37b662f07e282d76bbfcf06ee08b28a79fffeacbe3355913c8eb6b7  backend/tests/test_chat_r8_accuracy.py
f8b6f95b9a28a66c633f0fd62e38685c1f978e024c1ea791ad34bb4aef1e2d95  backend/tests/test_chat_review_r8.py
a031f5754d3d6120e7367ba929d299ee9da4ded73cf4501b60a8dcb03158e2d0  backend/tests/test_chat_review_hardening.py
69ea4848558ac21fff7a3364158f1907e85e6863d11f8a64fe94cb4742484a4d  backend/tests/test_phase6w_r1_1_acceptance.py
a56261398352bed11e8534b4027fac80892307b9de18c44fa6a9c6a1591d4c01  backend/tests/test_phase6w_r1_2_numeric_pipeline.py
559810a83994c26e26051a3a635ac0ec66247ba4552b2fd2e6983a1e545fe312  backend/tests/fundamental/test_phase6j_report_chat_copilot.py
f6e29feaaf9fdca986ba114c708fe2c2904501310ca961b1fe254ccf70e24e0a  backend/tests/fundamental/test_phase6u_report_chain_alignment.py
3ffc9fae8d8e80a5de0713a8a36b8bd88928706925d8f85c45f7061fcbe10085  backend/tests/test_phase6w_r2_6_synthesis_optimization.py
cf9d80c56b2b4f61dbb2bf81ca4f06362dbb37aa059fa9d627dd438f0e9abeb9  backend/tests/test_phase6w_r3_3_trace_durability.py
```

---
下一步：你需要操作

第一步独立复跑第八轮清单和本轮扩展用例。

```bash
backend/.venv/bin/python - <<'PYTEST'
import json
import subprocess
import sys
from pathlib import Path

manifest = Path("docs/reviews/chatbot_review_2026-11-07_r8_reproductions.json")
files = json.loads(manifest.read_text())["verification"]["backend"]["files"]
extra = [
    "test_chat_review_r8.py", "test_phase6w_r2_6_synthesis_optimization.py",
    "test_phase6w_r3_3_trace_durability.py", "test_phase6w_r3_3i_derived_fact_provenance.py",
    "test_phase6w_r3_3i2_3_citation_claim_boundary.py",
]
paths = list(dict.fromkeys([*files, *(f"backend/tests/{name}" for name in extra)]))
raise SystemExit(subprocess.call([sys.executable, "-m", "pytest", "-q", *paths]))
PYTEST

TRADING_CHAT_TEST_PG_URL="${R9_PRIVATE_PG_URL:?set a private Unix-socket PostgreSQL URL}" \
  backend/.venv/bin/python -m pytest -q backend/tests/test_chat_review_r7.py backend/tests/test_chat_review_r8.py
```

第二步锁定同一候选指纹，进入 R9 的真实模型对抗、固定负载、供应商超时、断线及浏览器验收。用正式索引中的未参与开发的表格核对字段覆盖率和缺失率，补齐东方财富观察时间及历史修订版本样本。 [第八轮验收条件](../../docs/reviews/chatbot_review_2026-11-07_r8.md#5-同批修复与第九轮衔接)
