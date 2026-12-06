---
目前完成的工作汇总：

已完成

1. **R6-01 · 财报期间与报告 ID 统一校验（P0）**
   - 在年份过滤前解析完整日期，将报告 ID、年份、期末日、报告类型合并到 `ReportPeriod`。选库、缓存复核和 RAG 入口按同一约束选中的报告继续执行。Copilot 在截断模型输入前检查完整问题里的约束。
   - 点分、横线、中文和斜线日期经两种年份顺序均可选中 2023 年半年报。指向 2024 年的 ID 被拒绝。正文与 API 的 ID 冲突时，SQL 和 RAG 调用均为零。正常一致的 ID 仍能命中缓存。 [报告约束](../../backend/app/services/report_period.py#L56) · [Copilot 校验](../../backend/app/agent/report_chat_copilot_agent.py#L1207)

2. **R6-02 · 相对历史行情门禁（P1）**
   - 昨日、前日、上周及上一交易日等市场数据问句进入现有历史能力检查。会话里的时间继承和 FinancialAgent 直接入口沿用同一检查。历史窗口未获数据能力验收时，向用户说明限制。
   - 原反例的最新 EOD 调用由一次变为零。新增回归也检查了默认 K 线零调用、相对时间追问，以及明确改问“最新”时正常进入当前 EOD。此前的近 20 日 K 线和明确财报期正例继续通过。 [历史意图](../../backend/app/services/research_availability.py#L84) · [入口回归](../../backend/tests/test_chat_review_r6.py)

3. **R6-03 · 报价数值纳入候选准入（P1）**
   - 缓存和报价源共用返回规范数值的校验器。至少存在一个可发布的正价格或有效涨跌幅才接纳候选。报价工具和金融事实目录使用同一规范化结果。数值有效的零涨跌幅可以单独发布。
   - 原反例的有时点负价被跳过，Sina 备选调用一次，缓存写入仅包含合格候选。首源、备选和过期缓存均没有合格数值时，异动正文、卡片及快照均无报价数字。 [报价校验](../../backend/app/services/market_data_provenance.py#L143) · [候选回退](../../backend/app/services/stock_data_service.py#L182) · [事实目录](../../backend/app/agents/grounded_financial_answer.py#L74)

```mermaid
flowchart TD
    A[读取报价缓存或供应商候选] --> B[核对证券、币种与观察时间]
    B --> C[规范化价格与涨跌幅]
    C --> D{有可发布数值}
    D -->|有| E[接纳候选]
    D -->|无| F[继续回退]
    E --> G[有效缓存、报价卡片与证据事实]
    F --> A
    F --> H[候选耗尽时返回报价不可用]
```

4. **验收结果**
   - 第六轮清单的 46 个后端文件加本轮回归文件，共 **47 个文件、929 项通过**，其中新增 **40 项**。SQL 选择、RAG 参数、报价缓存写入、实际主 Chat 路由和异动事实通过测试。外部检索和供应商使用替代边界。 [第六轮清单](../../docs/reviews/chatbot_review_2026-11-07_r6_reproductions.json) · [本轮测试](../../backend/tests/test_chat_review_r6.py)
   - 前端 **8 个文件、110 项通过**，生产构建通过。Vite CJS 弃用与大包提示仍在。
   - Alembic 唯一 head 为 `u9v0w1x2y3z4`。前序版本的离线升降级 SQL 通过检查，升级 SQL 含不可变触发器和级联外键。找到本地 libpq 17 客户端，回环端口 5432 和 54322 无响应，Docker daemon 不可达。真实 PostgreSQL 与具名供应商样本待验。
   - 工作树基线为 `release/demo-staging@e457475`。以下指纹对应本轮改动及测试。

```text
01b37d28fdd658ebafcae8986160a90e0e0a3e0c52ec2ae5cd9e3d6cd22fac01  backend/app/services/report_period.py
957dd7f28d6eeca5506b54b24627f7b6aaea0d5500bddc1718d02a8df8bb0af3  backend/app/agent/report_context.py
5ee7ad0dc0d4795690e5ddf372e499e26cefd4c673a0dff72e204895eb91a0ec  backend/app/agent/report_chat_copilot_agent.py
5f31e9263191196beb071883538ecf2fd5e08c60ee2ab5fa97c7e2407b58f1c9  backend/app/services/research_availability.py
e54f6630c14a19b7ecd7d86632a749160743646d9080739f5c8af9aff720d98e  backend/app/services/market_data_provenance.py
d9c446cd16b1b41c22ecd66c62c1edbceb255ecaf80a345d2bc45aa27836dc7b  backend/app/agents/chat_tools/stock_tools.py
f6c2128799421caff05bcfc9634f25372e328d2c6913b352b4299ca92b2d1317  backend/app/agents/grounded_financial_answer.py
f73d3017e3d0953c5532aebe6095f71a461884270e43e605277ff64e33d175b7  backend/tests/test_chat_review_r6.py
```

---
下一步：你需要操作

第一步在仓库根目录复跑后端清单及新增用例。前端用清单中 `verification.frontend.command` 执行测试，再运行 `npm run build`。

```bash
backend/.venv/bin/python - <<'PYTEST'
import json
import subprocess
import sys
from pathlib import Path

manifest = Path("docs/reviews/chatbot_review_2026-11-07_r6_reproductions.json")
files = json.loads(manifest.read_text())["verification"]["backend"]["files"]
raise SystemExit(subprocess.call([
    sys.executable, "-m", "pytest", "-q", *files, "backend/tests/test_chat_review_r6.py",
    "--disable-warnings", "--tb=short",
]))
PYTEST
```

第二步在隔离 PostgreSQL 准备前序 revision `t8u9v0w1x2y3` 和两个独立测试用户。通过环境注入隔离库的 `R7_ISOLATED_DATABASE_URL`。核对库名、服务器版本和前序 revision 后，在隔离库执行升降级演练。

```bash
cd backend
export DATABASE_URL="${R7_ISOLATED_DATABASE_URL:?set the isolated PostgreSQL URL}"
.venv/bin/alembic current
.venv/bin/alembic upgrade u9v0w1x2y3z4
# Run the checks below before downgrading the disposable database.
.venv/bin/alembic downgrade t8u9v0w1x2y3
.venv/bin/alembic upgrade u9v0w1x2y3z4
```

| 数据库用例 | 执行与记录 |
| --- | --- |
| 同会话并发 | 用两个连接发起依赖同一上下文版本的追问，检查行锁顺序、上下文版本、提交的正文与快照。被拒绝的旧版本不得发布对应的正文或卡片。 |
| 提交失败 | 在隔离库用只匹配测试会话的延迟约束触发器，在 COMMIT 阶段拒绝助手消息。检查原助手消息、快照和会话上下文一并回滚，并保留 SSE 输出。 |
| 跨账号回放 | A 发起异动问答。使用同一 session ID 和 message ID，验证 A 回放可复算，B 调用证据接口得到 404。 |
| 快照不可变与清理 | 对测试快照尝试 UPDATE 并核对拒绝与原哈希。软删会话后回放应为 404。单独物理删除测试助手消息并核对快照外键级联。 |
| 迁移 | 记录服务器版本、前后 revision、触发器与级联外键。降级后快照表和触发函数应消失，重升后重新运行回放正例。 |

[证据回放接口](../../backend/app/routers/chat.py#L157) · [证据迁移](../../backend/alembic/versions/2026_11_07_0001_chat_evidence_snapshots.py)

第三步固定下列供应商候选样本。每个样本记录实际提供方、证券和交易所、请求及观察时间与时区、原始字段、缓存状态、预期与实际结果。只保留所需字段及脱敏响应指纹。

| 样本 | 实际验收依据 |
| --- | --- |
| CN 报价与回退 | 用 `600519.SH` 核对东方财富和新浪。记录观察字段是否存在、适配后 UTC 时间、价格和涨跌幅。保留一次有合格备选的记录，并核对该次缓存及快照的来源。 |
| 过期缓存 | 固定一条已核对的供应商样本，等待缓存过期后在隔离环境模拟实时源失败。核对过期标签、原观察时间、币种和证据。 |
| K 线复权 | 用同一证券和窗口留存不复权及前复权两组数据，记录请求复权、供应商返回口径、因子版本、首末收盘价与日期，独立复算区间收益。 |
| 财报与披露版本 | 用 `600519.SH` 的半年报和年报对照正式披露文件与 Tushare 财务数据，记录报告 ID、`end_date`、`ann_date`、修订版本及可得时间，核对同一指标口径。 |

[新浪适配器](../../backend/app/data/providers/sina_provider.py) · [行情适配器](../../backend/app/data/providers/eastmoney_provider.py) · [Tushare 网关](../../backend/app/services/tushare_eod_gateway.py)

当前验收范围仍限于人工核对的个人研究。
