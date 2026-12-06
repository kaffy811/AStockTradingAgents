# TradingAgents Chatbot 第三轮复评

2026-11-07 · `release/demo-staging` · HEAD `e457475a99acd7c6d475d27abb379854fc741206`，评审对象为该提交上的当前工作树。以 R2 八项问题为基线，核对更新报告、涉及的主 Chat 默认路径、独立问财报入口、证据存储与前端 SSE。使用场景仍未指定，按受控个人研究和对外产品分别判断。更新报告中的上线步骤作为开发方自述和待验收项。 [开发更新报告](/Users/kaffy/Documents/TradingAgents/HKNA/update_report/update_186.md) · [R2 评审](/Users/kaffy/Documents/TradingAgents/docs/reviews/chatbot_review_2026-11-06_r2.md)

## 1. 执行摘要

结构化正文、共享财报准入、证据回放和提交后发布已通过本地回归。仍有两项 P0，显式交易所后缀可丢失，冲突的行情证券与币种可被标成已核验。另有三项 P1，历史 PE 回答成最新估值，双标的行情静默取第一只，未来报价可出现在工具进度。受控个人研究可限于核对单标的资料，对外投研及自动决策暂缓验收。

## 2. 架构与调用链

```mermaid
flowchart TD
    U[用户输入与会话] --> T[历史时点门禁]
    T -->|未拦截| R[路由与证券解析]
    R -->|盘后研究| E[证券主数据与 Tushare EOD]
    R -->|通用金融| F[FinancialAgent 再解析与调用工具]
    R -->|主 Chat 问财报| B[共享用户配额与 Redis 并发准入]
    H[独立问财报与代码解析] --> B
    B --> P[报告检索与 Copilot]
    E --> V[确定性数值和证据]
    F --> C[事实目录 → 模型 JSON 草稿 → 逐字段校验 → 代码渲染]
    F --> X[工具进度事件 → SSE → 前端面板 R3-05]
    C --> V
    V --> S[会话上下文、助手消息与证据快照]
    P -->|主 Chat| S
    P -->|独立 API| O[返回报告答案]
    S -->|提交后| A[SSE 正文与完成事件]
    S --> Q[归属和哈希校验后回放]
    T -. R3-03 历史 PE .-> E
    R -. R3-04 双标的只保留第一只 .-> E
    R -. R3-01 后缀丢失 .-> F
    F -. R3-02 原始证券与币种丢失 .-> C
```

主 Chat 具备当前 EOD 和估值摘要、行情/K 线工具、财报问答以及部分证据回放能力。通用正文的量化断言可以追到本轮事实目录，模型只能选择目录条目，正文由代码渲染。报告链及工具进度有各自的证据和发布边界。哈希能校验已保存内容与当时的快照是否一致，源端证券和币种校验见 R3-02。多 Agent 辩论、投票及其跨 Agent 截断在本次默认路径为 N/A，原因是配置默认关闭多 Agent。本轮对开启后的行为和线上覆盖配置未提供可运行证据，无法判断。 [默认配置](/Users/kaffy/Documents/TradingAgents/backend/app/core/config.py:113) · [多 Agent 开关](/Users/kaffy/Documents/TradingAgents/backend/app/core/config.py:273) · [正文事实契约](/Users/kaffy/Documents/TradingAgents/backend/app/agents/grounded_financial_answer.py:130)

### R2 关闭状态

| R2 | 本轮判断 | 依据与边界 |
|---|---|---|
| 01 无证据数值 | 原反例本地关闭 | 通用正文拒绝模型自由文案、串换字段的 claim，空目录跳过模型。新增 R3-02、R3-05 是事实输入和工具进度问题。 [测试](/Users/kaffy/Documents/TradingAgents/backend/tests/test_chat_review_r2.py:43) |
| 02 跨路由错股 | 部分关闭 | 单标的 EOD 切换后追问的旧用例通过。公告、PDF 回归替换了各自处理器，验证的是统一上下文出口。显式后缀和多标的见 R3-01、R3-04。 [测试](/Users/kaffy/Documents/TradingAgents/backend/tests/test_chat_review_r2.py:116) |
| 03 双入口预算 | 本地关闭，部署待验 | 两个公开入口都经由同一生成服务，以认证用户做准入。现有用例模拟 Redis；关闭限流配置时会跳过并发租约。 [独立入口](/Users/kaffy/Documents/TradingAgents/backend/app/routers/report_chat.py:320) · [主 Chat](/Users/kaffy/Documents/TradingAgents/backend/app/agents/chat_skills/report_explanation_skill.py:666) · [准入](/Users/kaffy/Documents/TradingAgents/backend/app/services/report_generation_budget.py:53) |
| 04 风险模板与空值 | 原反例本地关闭 | 已核对旧反例以及报价和 K 线缺值处理，缺失数值不会转成零。 [回归](/Users/kaffy/Documents/TradingAgents/backend/tests/test_chat_review_r2.py:442) |
| 05 历史数据可得性 | 部分关闭 | 已知未来披露、未来 RAG 文档和常见历史决策问法通过测试。历史指标路由及工具进度仍有缺口，供应商历史版本未验。 [测试](/Users/kaffy/Documents/TradingAgents/backend/tests/test_chat_review_r2.py:243) · [EOD 历史请求限制](/Users/kaffy/Documents/TradingAgents/backend/app/services/tushare_eod_gateway.py:177) |
| 06 证据回放 | 本地实现，部署待验 | 消息与快照由同一会话事务写入，回放校验会话及消息归属和两个哈希。范围是 EOD 和通用事实包。旧消息未回填，完整财报原文和供应商历史库不在该快照范围。 [同事务写入](/Users/kaffy/Documents/TradingAgents/backend/app/services/chat_service.py:568) · [回放](/Users/kaffy/Documents/TradingAgents/backend/app/services/chat_evidence.py:77) |
| 07 SSE 正文重复 | 原反例本地关闭 | 正文在提交后发出，跨端协议和提交失败用例通过。工具进度需独立收口，见 R3-05。 [保存及发布](/Users/kaffy/Documents/TradingAgents/backend/app/agents/chat_streaming.py:449) · [回归](/Users/kaffy/Documents/TradingAgents/backend/tests/test_chat_review_r2.py:342) |
| 08 截止时间与取消 | 部分关闭 | 公共时间预算、原生异步模型流、断线与流关闭回归通过。同步行情线程和真实网络中断的资源回收待验。 [截止时间](/Users/kaffy/Documents/TradingAgents/backend/app/core/request_deadline.py:21) · [回归](/Users/kaffy/Documents/TradingAgents/backend/tests/test_chat_review_r2.py:365) |

## 3. 问题清单

| # | 严重度 | 维度 | 位置 | 问题描述 | 事实/推断 | 影响 | 修复建议 |
|---|---|---|---|---|---|---|---|
| R3-01 | P0 | A/B | `FinancialAgent._run`、`_parse_code` | 通用研究和独立问财报均存在丢弃显式交易所后缀的路径 | 【事实】主 Chat 入口与独立报告解析函数组合已用样本复现 | 【推断】对有歧义或错误后缀的输入可返回另一证券数据，用户按原输入解读 | 将唯一确认的证券标识传到工具、报告查询和快照，显式后缀冲突时澄清 |
| R3-02 | P0 | A/B/D | `GetQuoteTool.run`、`collect_financial_facts` | 报价工具用请求标识覆盖原始证券字段，事实层又按市场推断币种 | 【事实】合成冲突报价被收入已核验目录，真实供应商发生率未知 | 【推断】错股、错币种可以进入正文及可回放快照 | 对请求标识和来源标识做一致性校验，保留实际供应商、币种及可得时间 |
| R3-03 | P1 | A/B | `requests_historical_decision`、`process_message` | 带历史日期的 PE 问法绕过历史门禁并查询最新 EOD | 【事实】真实路由搭配 EOD fixture 复现，正文明确写了较新的数据日期 | 【推断】将当前数值用于旧日期比较会使分析失真 | 路由和数据能力共用结构化时间意图，历史能力未验证时终止或澄清 |
| R3-04 | P1 | A/B | `_handle_stock_eod_research`、`build_context_delta` | 双标的行情只查第一只并提交为当前单标的 | 【事实】两个证券均被解析，实际只调一次网关，结果写入单一标的上下文增量 | 【推断】用户可能误以为另一只也被处理，随后指代默认落在第一只 | 单标的路由遇多个标的先澄清，或逐个取数并保留多标的上下文 |
| R3-05 | P1 | B/C | `FinancialAgent._run`、SSE `_emit`、`normalizeChatEvent` | 工具进度可显示随后被事实目录排除的报价 | 【事实】合成未来报价出现在成功事件，正文和事实目录均没有该价格。SSE 和前端消费链以代码核对 | 【推断】用户可在展开工具进度时看到未经核验的金融数值 | 进度只发状态和耗时，数值摘要从已验事实渲染并在提交后发布 |

### 证据与复现

**R3-01 · 显式交易所后缀。** 样本证券主数据只登记 `000001.SZ`。输入 `000001.SH K线走势` 时，真实解析器没有匹配，主 Chat 仍以 `CN/000001` 调 K 线并将替代工具返回的区间涨跌幅写进正文。独立问财报的两个函数串联时，`000001.SH` 被解析为 `(CN, 000001)`，随后重新推导成 `000001.SZ`。独立入口这项复现止于代码与查询标识转换。 [通用技能入口](/Users/kaffy/Documents/TradingAgents/backend/app/agents/chat_skills/general_financial_answer_skill.py:226) · [`_detect_intent`](/Users/kaffy/Documents/TradingAgents/backend/app/agents/financial_agent.py:215) · [`FinancialAgent._run`](/Users/kaffy/Documents/TradingAgents/backend/app/agents/financial_agent.py:538) · [`_parse_code`](/Users/kaffy/Documents/TradingAgents/backend/app/routers/report_chat.py:157) · [`_ts_code_for`](/Users/kaffy/Documents/TradingAgents/backend/app/agent/report_context.py:124)

```python
m = _CN_CODE.search(query)
if m:
    symbol = m.group(1)
    market = "CN"
```

```python
suffix = parts[1].upper()

if suffix in ("SH", "SZ", "BJ"):
    return "CN", symbol_part
```

**R3-02 · 事实目录的来源身份。** 调真实报价工具和事实收集函数，模拟行情服务对 `CN/600519` 返回 `CN/300750`、`USD`、`123`。目录生成了 `CN/600519`、`CNY`、`123`。原因是外层证券取自请求，原始证券与币种藏在 `raw`，而事实收集读取外层，缺币种时按市场补齐。目录里记录的来源为工具名。该用例验证边界防护，未涉及实际供应商响应。 [`GetQuoteTool.run`](/Users/kaffy/Documents/TradingAgents/backend/app/agents/chat_tools/stock_tools.py:145) · [`collect_financial_facts`](/Users/kaffy/Documents/TradingAgents/backend/app/agents/grounded_financial_answer.py:73) · [币种检查](/Users/kaffy/Documents/TradingAgents/backend/app/agents/grounded_financial_answer.py:84) · [事实来源字段](/Users/kaffy/Documents/TradingAgents/backend/app/agents/grounded_financial_answer.py:107)

```python
summary=f"当前价 {price}（{change_str}）",
data={"market": market, "symbol": symbol, "name": name,
      "price": price, "change_pct": change_str, "change_dir": change_dir,
      "as_of": quote.get("as_of") or quote.get("trade_date"),
      "raw": quote},
```

```python
if record.tool_name in {"stock_quote_tool", "get_quote_tool"}:
    currency = {"CN": "CNY", "HK": "HKD", "US": "USD"}.get(market, "")
    if data.get("currency") and data["currency"] != currency:
        continue
    mappings = [("price", currency, data.get("price", data.get("current_price"))), ("change_pct", "%", data.get("change_pct", data.get("pct_change")))]
```

**R3-03 · 历史日期和 PE。** `2024年6月30日 600519 PE是多少？` 被历史门禁判为 `False`，随后调用一次 EOD 网关。测试替身提供 2026-09-09 的数据，正文明确标记该日期并展示夹具中的 `19.82 倍`。网关在接到 `analysis_as_of` 时本身会拒绝历史请求，此处历史意图未传到网关。 [`requests_historical_decision`](/Users/kaffy/Documents/TradingAgents/backend/app/services/research_availability.py:26) · [EOD 路由匹配](/Users/kaffy/Documents/TradingAgents/backend/app/agents/chat_orchestrator.py:127) · [`get_company_snapshot`](/Users/kaffy/Documents/TradingAgents/backend/app/services/tushare_eod_gateway.py:190)

```python
research_intent = re.search(
    r"行情|收盘价|股价|财务指标|估值|复权|投资判断|当时|买卖|之前|"
    r"\b(?:quote|price|valuation|adjusted|as of)\b",
    text, re.IGNORECASE,
)
```

```python
_STOCK_EOD_RESEARCH_RE = re.compile(
    r"公司资料|公司概况|基本资料|EOD|eod|"
    r"近期情况|最近情况|近期表现|最近表现|近期估值|最近估值|"
    r"财务指标|ROE|roe|盘后|收盘价|收盘|交易日|行情|估值与财务|"
    r"(?:^|[^A-Za-z])(?:PE|PB)(?:[^A-Za-z]|$)"
```

**R3-04 · 双标的被缩成单标的。** 输入 `600519和300750行情`。解析器返回两个明确证券且 `ambiguity=False`，真实路由只调用 `get_company_snapshot("CN", "600519")`。`context_delta.subjects` 只有 `600519`，`requires_clarification=False`。本次验证到上下文增量，未为这个新反例另测下一轮指代。 [`_handle_stock_eod_research`](/Users/kaffy/Documents/TradingAgents/backend/app/agents/chat_orchestrator.py:1280) · [网关调用](/Users/kaffy/Documents/TradingAgents/backend/app/agents/chat_orchestrator.py:1293) · [`build_context_delta`](/Users/kaffy/Documents/TradingAgents/backend/app/agents/chat_context_delta.py:43)

```python
entity = entities[0]
market = str(getattr(entity, "market", "") or "CN").upper()
symbol = str(getattr(entity, "symbol", "") or "")
```

**R3-05 · 工具进度中的未来数值。** 用真实 `FinancialAgent.run` 接入返回 `2099-01-01`、`999.99` 的合成行情工具。事实目录为空，未调用模型，正文没有该价格，回调却已收到带数值的成功事件。SSE 会透传该事件，前端将 `result_summary` 作为工具摘要渲染。本次验证的是回调及消费代码，浏览器显示时序仍待验。 [`FinancialAgent._run`](/Users/kaffy/Documents/TradingAgents/backend/app/agents/financial_agent.py:575) · [事实日期检查](/Users/kaffy/Documents/TradingAgents/backend/app/agents/grounded_financial_answer.py:78) · [SSE `_emit`](/Users/kaffy/Documents/TradingAgents/backend/app/agents/chat_streaming.py:368) · [`normalizeChatEvent`](/Users/kaffy/Documents/TradingAgents/frontend/src/utils/chatEventNormalizer.js:84) · [进度面板](/Users/kaffy/Documents/TradingAgents/frontend/src/components/chat/ChatReasoningPanel.vue:45)

```python
await _emit("tool_call_result", {
    "tool_name":      "stock_quote_tool",
    "display_name":   record.display_name,
    "status":         record.status,
    "result_summary": record.result_summary,
```

```python
if event_type in ("final_answer", ETYPE_FINAL_ANSWER):
    reviewed_payloads[:] = [dict(payload)]
    return
sse = _make_sse(event_type, payload, mid=assistant_placeholder_id)
await queue.put(sse)
```

## 4. 评分卡与 Checklist

| 维度 | 得分 | 一句话理由 |
|---|---:|---|
| 逻辑链条 | 6/10 | 单标的跨路由和证据回放改善，后缀、多标的及部分早退路径仍未统一。 |
| A 股领域正确性 | 4/10 | 数值约束改善，证券身份、币种和历史估值仍有可复现的错配。 |
| LLM 工程 | 7/10 | 结构化草稿、空事实降级、截止时间和正文提交顺序改善，工具进度仍绕过同等校验。 |
| 代码质量 | 7/10 | 事实契约、公共准入、迁移与跨端回归可独立验证，路由之间仍各自解析实体和时间。 |
| 安全合规 | 6/10 | 双入口认证配额和证据回放归属校验可见，真实隔离及对外合规验收仍待完成。 |

| Checklist | 本轮结论 |
|---|---|
| A 调用链、状态、上下文与溯源 | 见架构和 R2 对照。单标的换股回归通过，多标的和后缀仍有缺口。默认路径的多 Agent 辩论、投票为 N/A，默认未启用。 |
| B 时点和复权 | EOD 能排除部分未来披露，快照显式历史参数会拒绝，历史 PE 路由仍漏拦。K 线工具以价格计算区间涨跌幅，底层默认前复权。历史复权版本、跨源一致性和修订财报 PIT 未验证。 [EOD 时点](/Users/kaffy/Documents/TradingAgents/backend/app/services/tushare_eod_gateway.py:76) · [区间涨跌幅](/Users/kaffy/Documents/TradingAgents/backend/app/agents/chat_tools/stock_tools.py:179) · [前复权默认](/Users/kaffy/Documents/TradingAgents/backend/app/services/stock_data_service.py:484) |
| B 交易规则 | 券商执行规则为 N/A，本轮范围是研究问答。交易类解释涉及主板、创业板、科创板、北交所、ST、T+1、停牌、新股无涨跌幅期时，需核实最新规则。本轮无交易规则数值结论，也没有相关规则专项回归。 |
| B 指标、代码与合规 | EOD 提供 `pe`、`pe_ttm`、`pb`、`roe`、`roe_waa` 等源字段，样本正文明确写 PE TTM。扣非、净资产平均口径、单季与累计、退市和更名映射未见足够样本，无法判断覆盖。通用研究正文有风险提示，所有财报和替代路径是否可能输出目标价或明确买卖指令需另验。投顾业务边界需核实最新规则。 [EOD 字段](/Users/kaffy/Documents/TradingAgents/backend/app/services/tushare_eod_gateway.py:220) · [正文限制](/Users/kaffy/Documents/TradingAgents/backend/app/agents/grounded_financial_answer.py:151) |
| C Prompt、工具与幻觉 | 用户问题和工具内容作为 user 消息，系统侧附 schema 契约。通用正文限制模型自由陈述，空事实跳过模型。工具超时、空数据和限流有降级路径，原始工具摘要及其他路径的注入和非量化忠实度仍待对抗验证。 [消息构造](/Users/kaffy/Documents/TradingAgents/backend/app/agents/financial_agent.py:1154) · [工具超时](/Users/kaffy/Documents/TradingAgents/backend/app/agents/financial_agent.py:367) |
| C 成本、缓存、流式、并发 | EOD 有快照缓存，财报共享请求准入，正文协议已回归。本轮未核算全链 token 和金额，也未验证真实多进程租约、缓存高并发和供应商取消。 [EOD 缓存](/Users/kaffy/Documents/TradingAgents/backend/app/services/tushare_eod_gateway.py:196) · [财报准入](/Users/kaffy/Documents/TradingAgents/backend/app/services/report_generation_budget.py:61) |
| D 工程、日志、密钥、测试及依赖 | 公共模块和回归用例边界清楚，准入异常记录错误类型。全仓密钥历史、PII 日志、干净依赖安装与依赖漏洞未纳入本轮。通过的是现有环境的定向测试与构建，交易制度和财务口径专项测试仍待验。 [准入异常日志](/Users/kaffy/Documents/TradingAgents/backend/app/services/report_generation_budget.py:75) |

## 5. 优先修复路线

1. **R3-01 统一证券标识。** 入口将主数据确认的 `market`、`symbol`、`exchange`、`ts_code` 作为同一个对象传到工具。显式后缀未确认或冲突时停止请求，独立问财报保留同样的标识。回归断言错后缀时工具和报告查询调用数为零。
2. **R3-02 在适配边界校验来源。** 分开记录请求与来源证券，币种、时点、供应商及复权版本按数据类型保留。冲突不得进入卡片、正文、摘要或快照。针对来源标识缺失的供应商定义专用契约，避免默认填入请求值后再做一致性校验。
3. **R3-03 统一时点与指标意图。** 先区分“历史某日可得数据”“已披露报告期”和“最近一期”，再选数据链。历史估值不支持 PIT 时直接返回统一状态。验收覆盖日期格式、PE/PB/ROE、以及报告期与披露日。
4. **R3-04 为单标的 EOD 加入口校验。** 短期遇两个明确标的则澄清并保留提及列表，长期支持多标的时按证券分别查询与展示。回归核对调用数、上下文增量及随后指代。
5. **R3-05 工具事件只暴露进度。** 将工具原始摘要留在内部，把可显示数值从校验后的事实目录生成并纳入提交后协议。回归以实际 SSE 事件驱动前端，断言未来数据、错股报价和提交失败均不会在正文、卡片或进度面板显示原值。

以下为 R3-01 与 R3-02 的接口示意。字段和错误类型应按项目现有模型对齐。

```python
security = await resolve_unique_security(query, require_explicit_exchange_match=True)
if security is None:
    return clarify_security()

quote = await quote_provider.get_quote(security.ts_code)
if not quote.matches_security_and_currency(security):
    return tool_unavailable("QUOTE_PROVENANCE_MISMATCH")

return build_quote_fact(
    security=security,
    observed_at=quote.observed_at,
    currency=quote.currency,
    source=quote.provider,
    value=quote.price,
)
```

## 6. 验证与待核实

| 验证项 | 本轮结果 |
|---|---|
| 后端定向 | 42 个文件，767 项通过。两份加固测试子集单跑 66 项通过，已包含在 767 中。开发报告另列 45 个文件、834 项，本轮独立测试集合较小。 |
| 前端和构建 | 6 个文件共 107 项通过。构建通过，仍有 Vite CJS 和包体积警告。 |
| 迁移 | Alembic 唯一 head 为 `u9v0w1x2y3z4`，与前一版本的离线 SQL 升降级均通过。未部署或应用数据库迁移。 |
| 反例 | 5 项发现由当前代码和替代数据边界复现。未访问真实供应商、模型或生产数据库。 |
| Redis | 临时实例无法绑定本地套接字，实际 Redis 多进程租约及异常释放留待隔离环境验证。 |

- 在隔离 Redis 与 PostgreSQL 中验证两个进程同时进入财报准入、取消释放、同会话竞争、提交失败、跨账号回放拒绝和快照不可更新。部署包需同时包含当前迁移的前序版本，且核对目标库已有的 revision。 [当前迁移](/Users/kaffy/Documents/TradingAgents/backend/alembic/versions/2026_11_07_0001_chat_evidence_snapshots.py:6) · [前序迁移](/Users/kaffy/Documents/TradingAgents/backend/alembic/versions/2026_10_27_0001_english_translations.py:5)
- 用真实供应商样本核对证券与币种、披露与修订时间、调整因子版本及 PE/ROE 口径。使用交易所最新规则核对交易类解释，并按实际产品模式另行核对投顾业务边界。
- 用部署配置实测生效路由、模型和同步工具取消后的资源释放，以及浏览器正文、卡片和工具进度的完整事件序列。
- 测试文件、夹具口径及精简观测记录可随评审复查。 [复现与验证清单](/Users/kaffy/Documents/TradingAgents/docs/reviews/chatbot_review_2026-11-07_r3_reproductions.json)
