# TradingAgents Chatbot 第六轮验收

2026-11-07 · `release/demo-staging` · 基线 `e457475a99acd7c6d475d27abb379854fc741206`。以当前工作树为对象，核对 R5 四项修复及其直接关联的主 Chat、财报 Copilot、报价回退与快照。开发报告所列 16 个文件的 SHA-256 均一致。使用场景沿用人工核对的个人研究与对外投研两档。 [开发报告](/Users/kaffy/Documents/TradingAgents/HKNA/update_report/update_189.md) · [R5 验收矩阵](/Users/kaffy/Documents/TradingAgents/docs/reviews/chatbot_review_2026-11-07_r5.md:120)

## 1. 执行摘要

R5 四个原始反例均通过，独立复跑 889 项后端和 110 项前端测试。扩展验收复现 1 项 P0 和 2 项 P1。财报点分日期和双来源报告 ID 仍可能选错报告，相对日期可落入最新 EOD，非法报价可提前结束回退。异动回放本地通过。当前限于人工核对的个人研究，真实存储和供应商验收可并行准备。

## 2. 调用链与 R5 关闭状态

```text
主 Chat → 历史时点门禁（R6-02）→ 证券解析 → EOD 或报价/K 线工具
                                          → 合格报价候选（R6-03）→ 事实目录
                                          → 正文及卡片 + 快照 → 提交 → SSE 与回放
主 Chat / 独立问财报 → 共用准入 → 期间及报告 ID（R6-01）→ SQL/缓存 → RAG → 回答
```

| R5 工作包 | 第六轮结论 | 核对依据 |
|---|---|---|
| A 报告期间 | 原反例通过，扩展验收有 P0 | 两种年份数组顺序锁定同一报告并复用通过复核的缓存。点分期间、正文和 API 各自提供 ID 的组合见 R6-01。 [年度选库回归](/Users/kaffy/Documents/TradingAgents/backend/tests/test_chat_review_r5.py:46) · [冲突回归](/Users/kaffy/Documents/TradingAgents/backend/tests/test_chat_review_r5.py:90) |
| B 历史窗口 | 原反例通过，扩展验收有 P1 | 历史绝对日期、年份及直接追问用例通过。明确相对日期仍可落入最新数据。 [历史行情回归](/Users/kaffy/Documents/TradingAgents/backend/tests/test_chat_review_r5.py:130) · [追问回归](/Users/kaffy/Documents/TradingAgents/backend/tests/test_chat_review_r5.py:150) |
| C 报价回退 | 原反例通过，扩展验收有 P1 | 无观察时间首源和缓存会跳过，合格过期缓存保留状态。已有时点但无可发布数值的候选仍会截断回退。 [回退回归](/Users/kaffy/Documents/TradingAgents/backend/tests/test_chat_review_r5.py:206) · [过期缓存回归](/Users/kaffy/Documents/TradingAgents/backend/tests/test_chat_review_r5.py:234) |
| D 发布与回放 | 本地关闭，R7 实证待验 | 异动和通用入口产生相同可复算收益。替代事务和回放验证覆盖提交失败、归属条件及哈希。真实 PostgreSQL 尚待验收。 [收益一致性回归](/Users/kaffy/Documents/TradingAgents/backend/tests/test_chat_review_r5.py:286) · [提交和回放回归](/Users/kaffy/Documents/TradingAgents/backend/tests/test_chat_review_r5.py:320) |

## 3. 问题清单

| # | 严重度 | 维度 | 位置 | 问题描述 | 事实与推断 | 影响 | 修复建议 |
|---|---|---|---|---|---|---|---|
| R6-01 | P0 | A/B | `parse_report_period`、`resolve_report_selection` | 多年份加报告 ID 时，点分期间可能未被解析。正文和 API 的 ID 冲突时，API ID 覆盖正文 | 【事实】真实 Copilot 两类输入均以 2024 年报告进入 RAG 边界。【推断】报告证据可与指定期间或文档错配 | 可能把错误期间或版本的 ROE 等指标用于回答 | 完整解析文本约束，再与 API 过滤和报告 ID 一起匹配 |
| R6-02 | P1 | A/B | `requests_historical_decision`、`_handle_stock_eod_research` | “上周”“昨天”的收盘请求未命中历史时点门禁 | 【事实】两例均调用当前 EOD 并显示夹具的最新日期。【推断】数据可能被误用于请求窗口 | 用户需自行识别日期错配 | 对相对日期解析明确窗口，能力未验证时禁止当前数据链替代 |
| R6-03 | P1 | C/D | `_accept_quote`、`validate_chat_quote`、`GetQuoteTool.run` | 有时点但无可展示数值的候选先被缓存，工具后置拒绝 | 【事实】首源负价且无涨跌幅时，备选调用数为零。【推断】可用行情被不合格候选挡住 | 报价错误降级，同一无效候选可能被重复读取 | 候选验收同时校验元数据和可发布数值，合格后再缓存 |

### 证据与复现

**R6-01 · 期间和报告 ID 尚未作为同一组约束。** 真实 Copilot 接收 `报告期 2023.06.30 ROE是多少？`、`years=[2024,2023]` 和 API `report_id=2`。替代数据库中的 ID 2 对应 2024 年半年报。点分日期未匹配独立年份，多个候选年份加 ID 触发提前返回，跳过后续完整日期解析。RAG 收到 ID 2 及 `years=[2024]`。改为 `2023-06-30` 后，RAG 零调用。第二个反例在问题中写 `report_id=1 的半年报 ROE是多少？`，API 传 `report_id=2`，同样以 ID 2 调用 RAG。两个反例使用替代检索边界，未观察真实模型生成具体财务数字。 [年份和日期表达式](/Users/kaffy/Documents/TradingAgents/backend/app/services/report_period.py:13) · [提前返回](/Users/kaffy/Documents/TradingAgents/backend/app/services/report_period.py:71) · [Copilot ID 选择](/Users/kaffy/Documents/TradingAgents/backend/app/agent/report_chat_copilot_agent.py:1207) · [SQL 选库 ID](/Users/kaffy/Documents/TradingAgents/backend/app/agent/report_context.py:213)

```python
if len(candidates) > 1:
    if report_id is not None or REPORT_ID_REFERENCE.search(normalized):
        return ReportPeriod(report_type=report_type, allowed_years=frozenset(candidates))
    return ReportPeriod(conflict=True)
year = next(iter(candidates), None)
```

```python
explicit_report_id = report_id or parse_explicit_report_id(normalized_question)
period = parse_report_period(
    normalized_question, years=years, report_types=report_types, report_id=explicit_report_id,
)
```

**R6-02 · 相对日期绕过历史行情门禁。** 主 Chat 对 `600519 上周收盘是多少？` 和 `600519 昨天收盘是多少？` 各调用一次最新 EOD，正文使用替代快照日期 `2026-09-09`。对照 `600519 上个月收盘是多少？` 返回历史不可用且网关零调用。两个漏拦表达均指向时间窗口，当前入口没有把窗口传给网关。 [历史范围词表](/Users/kaffy/Documents/TradingAgents/backend/app/services/research_availability.py:31) · [时点检查](/Users/kaffy/Documents/TradingAgents/backend/app/services/research_availability.py:81) · [EOD 入口](/Users/kaffy/Documents/TradingAgents/backend/app/agents/chat_orchestrator.py:1874)

```python
_HISTORICAL_SCOPE = re.compile(
    r"(?<![0-9])20[0-9]{2}(?:\s*年|[-/.][0-9]{1,2}(?![0-9])|[0-9]{4}(?![0-9]))"
    r"|(?<![0-9A-Z_.])20[0-9]{2}(?![0-9A-Z_.])"
    r"|(?<![0-9])20[0-9]{2}\s*Q[1-4](?![A-Z0-9])"
    r"|去年|前年|上季度|上个月|历史某日|\b(?:last year|last quarter|last month)\b",
```

**R6-03 · 元数据合格但无有效数值仍能截断回退。** 对真实 Chat 报价服务和工具注入首源结果，证券、币种和观察时间合法，价格为 `-10`，涨跌幅为空。服务接纳并将其写入缓存。工具随后返回 `MARKET_DATA_VALUES_UNAVAILABLE`，带有效报价的 Sina 替身调用为零。对照仅移除首源时点，回退即成功。该用例验证的是回退契约，供应商实际异常比例未知。 [`validate_chat_quote`](/Users/kaffy/Documents/TradingAgents/backend/app/services/market_data_provenance.py:106) · [缓存前选择](/Users/kaffy/Documents/TradingAgents/backend/app/services/stock_data_service.py:211) · [工具数值门禁](/Users/kaffy/Documents/TradingAgents/backend/app/agents/chat_tools/stock_tools.py:145)

```python
except (TypeError, ValueError):
    pass

if price == "—" and change_str == "—":
    return _market_data_failure(self.name, "MARKET_DATA_VALUES_UNAVAILABLE")
```

```python
if not self._accept_quote(market, symbol, {"data": data, "provider": name}, observation_cutoff):
    fallback_chain.append({"source": name, "error": "CHAT_QUOTE_PROVENANCE_UNAVAILABLE"})
    continue
fallback_chain.append({"source": name, "status": "ok"})
cache.set_quote_cache(market, symbol, data, name, fallback_chain)
```

## 4. 评分与验收范围

| 维度 | 得分 | 理由 |
|---|---:|---|
| 逻辑链条 | 7/10 | 异动与通用事实已对齐，期间和报告 ID 仍有解析分歧。 |
| A 股领域正确性 | 5/10 | 常见历史和报告期反例关闭，日期组合仍有错配且真实财务口径样本未验。 |
| LLM 工程 | 7/10 | 正文和回放复用计算事实，RAG 能否取对报告仍有一个 P0。 |
| 代码质量 | 7/10 | 定向回归可复跑，报告约束及报价接纳仍需合并判断。 |
| 安全合规 | 7/10 | 替代回放与提交失败用例通过，真实数据库隔离和对外产品合规尚未验收。 |

本轮范围沿用 R5。默认多 Agent 辩论、投票和交易执行为 N/A，原因是当前验收对象为默认研究问答。已有报价时点、证据链及 SSE 回归，真实供应商限流、前复权因子版本、财报披露修订、单季和累计的实样、外部内容注入与运行成本分别留给 R7 至 R9。交易及合规具体规则需核实最新规则。 [R5 范围和放行条件](/Users/kaffy/Documents/TradingAgents/docs/reviews/chatbot_review_2026-11-07_r5.md:182)

## 5. 同批收尾与 R7 并行验收

| 优先级 | 改法与通过条件 |
|---|---|
| 1 · R6-01 | 先解析完整日期、年份和文本报告 ID，识别不一致后再做年份集合和 API ID 约束。SQL、缓存、RAG 使用同一份结果。点分、短横线、中文日期及年份数组排列结果一致，冲突的文本/API ID 让 RAG 调用为零。正常指定 ID 与期间的正例仍能进入检索。 |
| 2 · R6-02 | 以同一个市场时区解析绝对日期与相对窗口，明确历史窗口后先核对数据能力。测试覆盖昨日、前日、上周及历史追问，固定时钟和交易日样本。缺能力时当前 EOD 和默认 K 线零调用。支持的当前和近期窗口继续走正常工具。 |
| 3 · R6-03 | 用同一数值规范化结果决定缓存、回退与展示。至少有一个可展示的价格或涨跌幅时才接纳候选。验证无效首源、无效缓存、备选成功以及所有源失败。失败结果不向正文、卡片和快照提供无效数字。 |
| 4 · R7 PostgreSQL | 与以上改动并行准备隔离库和两个测试身份。固定候选版本后实测同会话并发、提交失败、跨账号拒绝、不可变触发器、删除级联和迁移升降级。记录版本、各用例的数据库结果和前端可见结果。 |
| 5 · R7 供应商样本 | 并行准备具名样本，覆盖带时间报价、过期缓存、失败回退、K 线复权和财报期间/披露版本。记录请求标的、源字段、观察/披露时点、预期结果及实际结果。对未验证的能力保留未验收状态。 |

报告约束合并示意。选择器与缓存复用同一对象。

```python
period = parse_explicit_period_and_year(question)
text_id = parse_explicit_report_id(question)
if report_id is not None and text_id is not None and report_id != text_id:
    return conflict("REPORT_ID_CONFLICT")
return bind_report_constraints(period, allowed_years, report_id or text_id)
```

R6 四个原反例已关，扩展验收的三项进入同一修复批次。R7 环境和样本准备可同步推进。候选定版后，把修复后的实际入口回归和真实环境证据绑定到同一源码指纹。维持人工核对的个人研究范围。

## 6. 验证记录与待核实

| 项目 | 本轮结果 |
|---|---|
| 文件一致性 | 16 个文件指纹与开发报告一致。 |
| 后端 | 按同一清单复跑 46 个文件，889 项通过，含 30 项 R5 新增回归。 |
| 前端 | 8 个文件、110 项通过。生产构建通过，Vite CJS 和大包提示仍在。 |
| Alembic | 单一 head 为 `u9v0w1x2y3z4`，与前序版本离线 SQL 升降级通过。 |
| PostgreSQL | 当前环境未找到 PostgreSQL 服务命令，Docker daemon 不可达。真实并发、触发器和跨账号隔离继续等待隔离实例。 |
| 供应商与 Redis | 新反例使用替代数据边界。真实供应商样本待验。Redis 沿用第四轮独立双进程验证结果。 |
| 工作树 | `git diff --check` 通过。此次新增验收记录和复现清单，未修改业务源码、部署或应用迁移。 |

[第六轮复现与验证清单](/Users/kaffy/Documents/TradingAgents/docs/reviews/chatbot_review_2026-11-07_r6_reproductions.json)
