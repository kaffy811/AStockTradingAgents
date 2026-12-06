# TradingAgents Chatbot 第五轮增量复评

2026-11-07 · `release/demo-staging` · HEAD `e457475a99acd7c6d475d27abb379854fc741206`。评审对象为该提交上的当前工作树，范围是 R4 五项修复及直接关联的默认主 Chat、独立问财报、行情适配、证据回放和前端展示。使用场景按受控个人研究和对外投研分别评估。更新报告提供改动和验收线索。 [开发更新报告](/Users/kaffy/Documents/TradingAgents/HKNA/update_report/update_188.md) · [第四轮复评](/Users/kaffy/Documents/TradingAgents/docs/reviews/chatbot_review_2026-11-07_r4.md)

## 1. 执行摘要

第四轮原反例全部通过。本轮复现 1 项 P0、3 项 P1。多年份过滤会选错财报，历史行情漏拦，缺时点报价阻断回退，异动收益缺少回放证据。第六轮并行修复四项并启动隔离验收，第十轮前按同一候选版本判定放行。当前可做人工核对的个人研究，对外投研和自动决策暂缓验收。

开发下一步集中看第 5 节的四项验收矩阵。真实 PostgreSQL 和供应商样本可同时准备，第 7 节列明第六至十轮的放行条件。

## 2. 架构与调用链

```mermaid
flowchart LR
    Q[主 Chat 问题和会话] --> H[历史意图门禁 R5-02]
    H --> S[证券主数据与路由]
    S -->|EOD| E[近期 Tushare 快照]
    S -->|通用或异动| T[行情工具]
    T --> V[供应商、缓存与时点验证 R5-03]
    T --> K[日期与首末收盘价校验]
    V --> C[事实目录或异动模板]
    K --> C
    R[独立问财报与证券冲突检查] --> G[共享财报准入]
    S -->|问财报| G
    G --> D[合并报告期与 API 过滤 R5-01]
    D --> F[选择报告、检索证据与回答]
    C --> B[正文及适用的快照 R5-04]
    E --> B
    B --> O[事务提交后发布与按归属回放]
```

默认链路支持当前盘后数据、报价和 K 线、指定报告期问答以及部分证据快照。证券、行情时点、报告期间和回放资格分别在路由、适配器、选择器和持久化层判定。默认多 Agent 关闭，辩论、投票和跨 Agent 截断在本轮默认路径为 N/A。可选运行模式的部署配置未提供可复核的实测结果，无法判断。 [默认模式](/Users/kaffy/Documents/TradingAgents/backend/app/core/config.py:113) · [多 Agent 配置](/Users/kaffy/Documents/TradingAgents/backend/app/core/config.py:273) · [证据快照入口](/Users/kaffy/Documents/TradingAgents/backend/app/services/chat_evidence.py:43)

| R4 | 关闭状态 | 本轮核对结果 |
|---|---|---|
| 01 半年报/Q2 误选年报 | 原反例通过，期间合并部分关闭 | 单一明确期间、两种半年报编码、错期间缓存和显式 ID 反例通过。多年份过滤仍可改写明确年份。 [R4 回归](/Users/kaffy/Documents/TradingAgents/backend/tests/test_chat_review_r4.py:49) |
| 02 K 线端点 | 原反例本地关闭 | 末端缺价和非法价格被拒。有效区间用日期和首末价重算，通用事实保留两个端点。异动路径的回放缺口见 R5-04。 [工具计算](/Users/kaffy/Documents/TradingAgents/backend/app/agents/chat_tools/stock_tools.py:238) · [目录复算](/Users/kaffy/Documents/TradingAgents/backend/app/agents/grounded_financial_answer.py:105) |
| 03 问财报裸代码冲突 | 原反例本地关闭 | URL 与问题的明确六位代码不一致时拦截。带标签报告 ID、带单位金额和百分比的回归通过。 [独立入口](/Users/kaffy/Documents/TradingAgents/backend/app/routers/report_chat.py:298) · [R4 回归](/Users/kaffy/Documents/TradingAgents/backend/tests/test_chat_review_r4.py:168) |
| 04 历史年份估值 | 原估值反例通过，时间覆盖部分关闭 | 中英文年份、季度估值及带空格日期均通过。历史收盘和 K 线漏拦见 R5-02。 [R4 回归](/Users/kaffy/Documents/TradingAgents/backend/tests/test_chat_review_r4.py:197) |
| 05 报价新鲜度 | 原显示反例通过，供应商回退部分关闭 | 过期价显示状态、币种及时间，无时点价隐藏。供应商选择和缓存早于观察时间校验。 [行情工具](/Users/kaffy/Documents/TradingAgents/backend/app/agents/chat_tools/stock_tools.py:137) · [报价卡片回归](/Users/kaffy/Documents/TradingAgents/frontend/src/tests/chatR4QuoteCard.test.js) |

## 3. 问题清单

| # | 严重度 | 维度 | 位置 | 问题描述 | 事实/推断 | 影响 | 修复建议 |
|---|---|---|---|---|---|---|---|
| R5-01 | P0 | A/B | `parse_report_period`、`ReportChatCopilotAgent._do_chat` | 多年份过滤先取首项，问题明确年份仅作列表成员检查 | 【事实】问 2023 年半年报，真实 Copilot 用 2024 年报告 ID 调用检索 | 【推断】下游可能把其他年份 ROE 或现金流用于本期分析 | 显式年份与 API 过滤取交集，唯一后再选库 |
| R5-02 | P1 | A/B | `requests_historical_decision`、EOD 与 K 线入口 | “收盘”和“K 线”未纳入历史行情识别 | 【事实】主 Chat 调用了当前 EOD 或默认 K 线工具 | 【推断】较新的行情或与请求不匹配的窗口会进入历史分析 | 按数据能力解析时间窗口，历史未验证时拒绝或澄清 |
| R5-03 | P1 | C/D | `StockDataService._get_quote_cn`、`GetQuoteTool.run` | 无时点的首选源先被缓存并返回，工具拒绝后已无法回退 | 【事实】真实 Eastmoney 适配器配合替代数据时，Sina 调用数为零 | 【推断】可取得合格行情时仍显示不可用，无效缓存可持续占用选择结果 | 在 Chat 报价回退和缓存接纳时使用同一校验 |
| R5-04 | P1 | A/D | `StockAnomalySkill.run`、`build_evidence_payload` | 异动正文展示 K 线收益，缺少用于快照的结构化事实 | 【事实】同一组 K 线在异动正文显示收益，快照构建返回 `None` | 【推断】复查异动结论时无法从快照回放两端收盘价 | 渲染和保存共用已核验事实，按实际发布内容生成快照 |

### 证据定位与复现

**R5-01 · 问 2023 年半年报却取 2024 年。** 将同一证券的 2023 和 2024 年半年报交给真实 Copilot 的报告选择流程。输入 `2023年半年报 ROE是多少？`，附 `years=[2024,2023]`。代码判定无冲突，SQL 绑定 `2024-06-30`，检索调用使用 2024 年报告 ID。仅调换数组顺序为 `[2023,2024]`，查询就变为 2023 年报告。单传 `[2024]` 则正确拒绝。公开问财报请求接收年份列表并传给生成服务。本次以替代数据库和检索边界记录实际选择，未生成 ROE 答案。 [`parse_report_period`](/Users/kaffy/Documents/TradingAgents/backend/app/services/report_period.py:61) · [选库 SQL](/Users/kaffy/Documents/TradingAgents/backend/app/agent/report_context.py:248) · [Copilot 解析](/Users/kaffy/Documents/TradingAgents/backend/app/agent/report_chat_copilot_agent.py:1206) · [HTTP 年份参数](/Users/kaffy/Documents/TradingAgents/backend/app/routers/report_chat.py:379)

```python
report_type = next(iter(text_types), None)
match = _YEAR.search(text)
year = years[0] if years else int(match[1]) if match else None
if years and match and report_type and int(match[1]) not in years:
    return ReportPeriod(conflict=True)
```

**R5-02 · 历史收盘和 K 线查询仍走当前链。** `2024年6月30日 600519 收盘是多少？` 进入 EOD，网关调用一次，正文标出夹具的较新日期 `2026-09-09`。加一个“价”字后，原请求被正确拒绝且网关零调用。`600519 2024年 K线走势` 调用默认 K 线工具一次，调用只携带证券参数，未传历史起止时间。EOD 入口复用同一历史门禁，因此当前的第二次检查也放行。数据来自夹具和替代工具，未访问实盘。 [`requests_historical_decision`](/Users/kaffy/Documents/TradingAgents/backend/app/services/research_availability.py:51) · [EOD 匹配包含收盘](/Users/kaffy/Documents/TradingAgents/backend/app/agents/chat_orchestrator.py:129) · [EOD 二次检查](/Users/kaffy/Documents/TradingAgents/backend/app/agents/chat_orchestrator.py:1276) · [K 线调用](/Users/kaffy/Documents/TradingAgents/backend/app/agents/financial_agent.py:644)

```python
research_intent = re.search(
    r"行情|收盘价|股价|财务指标|估值|复权|投资判断|当时|买卖|之前|"
    r"\b(?:quote|price|valuation|adjusted|as of)\b",
    text, re.IGNORECASE,
)
```

**R5-03 · 缺时点的成功响应中止报价回退。** 用真实 Eastmoney 适配器解析合成 HTTP 响应，得到无观察时间的报价。真实服务将它作为首源成功结果写入缓存并返回，Sina 替身调用数为零。报价工具随后拒绝该结果并返回 `MARKET_DATA_OBSERVATION_UNAVAILABLE`。对照用例仅让首源抛异常，Sina 随即被调用并返回通过校验的带时点报价。证明的是回退顺序，当前真实行情覆盖率仍需验收。 [Eastmoney 返回字段](/Users/kaffy/Documents/TradingAgents/backend/app/data/providers/eastmoney_provider.py:188) · [`StockDataService._get_quote_cn`](/Users/kaffy/Documents/TradingAgents/backend/app/services/stock_data_service.py:177) · [`GetQuoteTool.run` 时点门禁](/Users/kaffy/Documents/TradingAgents/backend/app/agents/chat_tools/stock_tools.py:137)

```python
for provider, name in providers:
    try:
        data = provider.get_quote("CN", symbol)
        fallback_chain.append({"source": name, "status": "ok"})
        cache.set_quote_cache("CN", symbol, data, name, fallback_chain)
```

**R5-04 · 异动收益未进入可回放快照。** 两条主 Chat 输入共用真实 K 线工具和合成的 6 月 27 日至 28 日两根 K 线，收盘价为 `100` 和 `110`。`600519为什么涨` 的异动回答发布 `+10.00%`，但 `build_evidence_payload` 返回 `None`。`600519 K线走势` 的通用回答对同一行情生成包含起止日期和端点价格的快照。消息保存代码仅在快照构建有结果时写入快照行。两路径均未使用真实模型或数据库。 [异动收益渲染](/Users/kaffy/Documents/TradingAgents/backend/app/agents/chat_skills/stock_anomaly_skill.py:119) · [`StockAnomalySkill.run` 返回数据](/Users/kaffy/Documents/TradingAgents/backend/app/agents/chat_skills/stock_anomaly_skill.py:188) · [`build_evidence_payload`](/Users/kaffy/Documents/TradingAgents/backend/app/services/chat_evidence.py:55) · [`save_assistant_message` 写入条件](/Users/kaffy/Documents/TradingAgents/backend/app/services/chat_service.py:568)

```python
    answer=answer,
    tool_events=events,
    cards=cards,
    data={"status": "completed", "resolved_entity": stock},
)
```

```python
rows = [
    _scalars(row, _GENERAL_FIELDS) for row in (skill.get("verified_facts") or [])[:30]
    if isinstance(row, dict)
]
kind = "financial_fact_catalog"
```

## 4. 评分卡与 Checklist

| 维度 | 得分 | 一句话理由 |
|---|---:|---|
| 逻辑链条 | 6/10 | 原端点与标的反例已关，显式报告年份和异动回放仍有跨层缺口。 |
| A 股领域正确性 | 5/10 | 半年报单期间、K 线端点和缓存报价显示改善，多个过滤年份可使选期错误。 |
| LLM 工程 | 7/10 | 通用事实由代码复算，报告仍依赖选对文档，单季口径提示尚缺真实输出验收。 |
| 代码质量 | 7/10 | 期间和区间计算已有可复用函数，路由、供应商回退与快照使用的约束仍不一致。 |
| 安全合规 | 7/10 | 既有归属校验和 Redis 双进程验收仍有记录，真实 PostgreSQL 和对外合规待验。 |

| Checklist | 本轮结论 |
|---|---|
| A 路由、记忆、证据 | 见调用链、R4 关闭状态和 R5-04。此前双标的澄清和指代回归在本轮选集内。多 Agent 默认关闭，其辩论和投票为 N/A。 |
| B 时点和复权 | 历史估值拒绝通过已知用例，历史行情有新增反例。K 线区间记复权请求口径，供应商实际复权版本及历史修订仍待样本。 |
| B 财务指标、证券和合规 | 半年报与单季分开已写入财报提示，真实指标表头、扣非、平均净资产、单季与累计、退市更名及对外合规未验。通用 EOD 和 K 线数值由数据及代码计算。多年份合并仍会改变用于解释的财报。 [报告提示](/Users/kaffy/Documents/TradingAgents/backend/app/agent/report_chat_copilot_agent.py:1781) |
| B 交易规则 | 交易执行为 N/A，范围是研究问答。交易制度解读涉及主板、创业板、科创板、北交所、ST、T+1、停牌与新股限制时需核实最新规则，本轮无具体规则数值结论。 |
| C Prompt、工具与性能 | 事实目录、SSE 过滤、缓存状态展示通过定向回归。供应商回退仍有边界问题。真实模型抗注入、延迟、token 账单和线上并发未实测。 |
| D 工程和安全 | 定向测试、构建和迁移 SQL 复跑通过。全仓密钥历史、PII 日志、干净安装、依赖漏洞和真实数据库事务不在本轮实测范围。 |

## 5. 第六轮修复包与快速验收

把四项修复放在同一个验收批次。报告期与历史意图各自修改现有解析入口。行情与证据按同一事实契约开发，分别核对供应商回退和发布行为。基础设施与测试夹具可先并行准备。

| 工作包 | 实现边界 | 合并前须看到的结果 |
|---|---|---|
| A · R5-01 P0 报告期间 | 以现有 `ReportPeriod` 为共同契约。明确文本年份用于选库，API 年份是允许范围。只有多年份过滤而没有唯一期间时，单报告链要求选择。缓存命中按同一期间复核。 | 同问 2023 年半年报，交换 `[2024,2023]` 的顺序，SQL、缓存命中结果和 RAG 选择均锁定同一份 2023 年半年报。只允许 2024 年、报告 ID 指向错误期间、期间互相冲突时，RAG 调用为零。保留半年报、Q2、年报和正常缓存命中的正例。 [期间解析](/Users/kaffy/Documents/TradingAgents/backend/app/services/report_period.py:50) · [选库](/Users/kaffy/Documents/TradingAgents/backend/app/agent/report_context.py:214) · [缓存复核](/Users/kaffy/Documents/TradingAgents/backend/app/agent/report_chat_copilot_agent.py:1306) |
| B · R5-02 P1 历史数据能力 | 在现有路由和工具间传递同一时间意图，区分当前快照、历史行情与已披露报告期。EOD 和默认 K 线入口校验所需数据能力。 | 从主 Chat 复现历史“收盘”“收盘价”“K 线走势”“PE”，覆盖中文日期、裸年份和追问中继承的日期。历史能力未验证时，当前 EOD 和默认 K 线调用均为零。当前行情及明确报告期的正例仍进入对应数据链。 [历史门禁](/Users/kaffy/Documents/TradingAgents/backend/app/services/research_availability.py:51) · [EOD 二次检查](/Users/kaffy/Documents/TradingAgents/backend/app/agents/chat_orchestrator.py:1276) · [默认 K 线调用](/Users/kaffy/Documents/TradingAgents/backend/app/agents/financial_agent.py:644) |
| C · R5-03 P1 行情来源与回退 | 让 Chat 报价的缓存读取、候选来源回退和最终工具使用同一证券、币种与观察时间校验。保留普通行情接口契约，继续用实际行情观察时间标记报价。 | 无时点首源或不合格缓存后，带时点的备选源成功。可回放、可展示的报价来自通过校验的候选。所有源均不合格时返回不可用，卡片、正文和证据均无报价数值。校验合法缓存命中和过期状态。 [候选源循环](/Users/kaffy/Documents/TradingAgents/backend/app/services/stock_data_service.py:177) · [行情来源校验](/Users/kaffy/Documents/TradingAgents/backend/app/services/market_data_provenance.py:26) |
| D · R5-04 P1 发布与回放 | 将异动报价和区间收益纳入现有事实目录。异动模板、卡片和快照从同一批已核验事实取值。 | 同一组 K 线经通用与异动两条实际入口，发布的收益均与快照一致。回放可以复算首末价格、日期和涨跌幅。提交失败时正文和卡片均未发布。真实 PostgreSQL 回放由第 7 节 R7 补证。 [异动渲染](/Users/kaffy/Documents/TradingAgents/backend/app/agents/chat_skills/stock_anomaly_skill.py:119) · [事实目录](/Users/kaffy/Documents/TradingAgents/backend/app/agents/grounded_financial_answer.py:74) · [快照构建](/Users/kaffy/Documents/TradingAgents/backend/app/services/chat_evidence.py:43) |

明确年份与请求过滤合并示意，按现有 `ReportPeriod` 结构接入。

```python
if explicit_year is not None:
    if allowed_years and explicit_year not in allowed_years:
        return ReportPeriod(conflict=True)
    year = explicit_year
elif len(allowed_years) == 1:
    year = allowed_years[0]
elif not allowed_years:
    year = None
else:
    return require_period_selection()
```

### 快速验证顺序

1. **每个修复分支先跑新增反例与对应正例。** 验证最终报告 ID、实际工具调用数、快照内容和用户可见输出。保留 R5 的修复前观察结果，修复后把相反的预期固化到常规测试中。
2. **四项合并后跑一次快速守门。** 在仓库根目录执行下列命令，再加入本批新增测试。定向套件通过后，合并候选再跑第 6 节所列的完整定向集合、生产构建和迁移检查。

```bash
backend/.venv/bin/python -m pytest -q \
  backend/tests/test_chat_review_hardening.py \
  backend/tests/test_chat_review_r2.py \
  backend/tests/test_chat_review_r3.py \
  backend/tests/test_chat_review_r4.py

(cd frontend && npm test -- \
  src/tests/chatR2AnswerProtocol.test.js \
  src/tests/chatR3ToolProgress.test.js \
  src/tests/chatR4QuoteCard.test.js)
```

3. **每批交付附一份可核对结果。** 记录候选提交或源码指纹、变更路径、完整测试命令、修复前后观测差异、实测与替代数据的分界及仍开放的问题。任一阻断项缺少实际入口证据时，保留该项状态。

## 6. 验证与待核实

| 验证项 | 本轮结果 |
|---|---|
| 后端 | 独立选取 45 个文件，859 项通过，包含 R4 新增 25 项。开发侧报告的 47 个文件、907 项为另一集合。 |
| 前端 | 8 个文件、110 项通过。生产构建通过，仍有 Vite CJS 和大包提示。 |
| 快速守门基线 | 本次优化评审时复跑了第 5 节的既有套件，后端 115 项、前端 5 项通过。该结果记录修复前基线，R6 仍须加入四项新反例的正反用例。 |
| 数据库 | Alembic 唯一 head 为 `u9v0w1x2y3z4`，与前序版本的离线 SQL 升降级通过。真实 PostgreSQL 行锁、触发器和跨账号回放待验。 |
| Redis | 第四轮已独立验证真实双进程并发拒绝、取消释放和小时配额。本轮沿用该验收记录。 |
| 新反例 | 四项均使用真实应用逻辑和替代外部边界复现。未调用实盘供应商或真实模型。 |
| 工作树 | `git diff --check` 通过。本轮只新增复评报告和复现记录，未改业务代码、部署或应用迁移。 |

- PostgreSQL 验收需同时核对目标库 revision 和前序迁移打包。 [当前迁移](/Users/kaffy/Documents/TradingAgents/backend/alembic/versions/2026_11_07_0001_chat_evidence_snapshots.py:6) · [前序迁移](/Users/kaffy/Documents/TradingAgents/backend/alembic/versions/2026_10_27_0001_english_translations.py:5)
- 真实供应商样本仍需核对报价时点、缓存时效、调整因子及财报期间与披露修订。对外投研验收按实际产品范围核实最新规则。
- 复现参数、观察结果和定向测试文件见清单。 [第五轮复现与验证清单](/Users/kaffy/Documents/TradingAgents/docs/reviews/chatbot_review_2026-11-07_r5_reproductions.json)

## 7. 第六至十轮收尾与放行

轮次表示验收关口。R7 的环境和样本、R8 的对抗样本和 R9 的测量脚本从 R6 开始并行准备。候选提前满足全部关口时可提前验收。

| 关口 | 交付与退出条件 |
|---|---|
| R6 · 数据链正确性 | 四项 R5 反例关闭，新增正反例从实际入口通过，R1 至 R4 对应回归无退化。明确报告期间、历史能力、报价回退和事实快照均可独立核验。 |
| R7 · 真实数据与隔离存储 | 在隔离 PostgreSQL 实测同会话并发提交、提交失败原子性、跨账号回放拒绝、快照更新拒绝和删除级联。用来源样本核对报价观察时间、缓存状态、币种、K 线复权口径以及财报期间和披露时间。记录每项样本的供应商、日期和预期。任一外部能力未验或不满足要求时标记该能力未获验收。 |
| R8 · 投研准确性与安全 | 固定一批未用于调试的样本，覆盖简称歧义、换股追问、年度与单季混用、PE/ROE/经营现金流口径、历史时点、数据缺失、资料注入及明确买卖指令。逐条核对标的、时点、口径和证据。支持范围内的样本应给出可核验结论，缺数据或不支持的样本应明确限制。交易及合规测试按届时的正式规则和产品模式验收。 |
| R9 · 稳定性与运行成本 | 用目标部署配置和固定测试负载记录通用、EOD、财报三条链路的 P50/P95、超时、token、缓存命中和取消后的资源释放。先锁定候选前的基线和可接受阈值，再比较候选。覆盖 Redis 限流故障、供应商超时、断线和提交失败。使用真实浏览器核对正文、卡片、进度与证据查看。 |
| R10 · 候选放行 | 锁定同一个代码、迁移和部署配置版本，复跑关键入口和全部阻断用例，核对之前关口的证据适用于该候选。完成隔离环境升级和回滚演练，记录批准的产品模式和数据覆盖。候选变更后重跑受影响关口。 |

**拟采用的放行标准**以现有研究问答能力为范围。所有已知 P0 和影响事实正确性、数据隔离、发布完整性或承诺能力可用性的 P1 均关闭。固定验收集中，错证券、错期间、错单位、越时点、跨账号回放、未提交正文发布的观察次数均为零。范围内的行情数值均可关联事实快照，财报结论可关联报告 ID、期间及原文证据。正常问题同时通过正例，支持能力有真实样本证明。缺少实证的能力仍标记为未获验收。第十轮以达标证据决定可放行的范围。
