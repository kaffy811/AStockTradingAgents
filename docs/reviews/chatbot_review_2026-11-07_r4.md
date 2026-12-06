# TradingAgents Chatbot 第四轮复评

2026-11-07 · `release/demo-staging` · HEAD `e457475a99acd7c6d475d27abb379854fc741206`。评审对象为该提交上的当前工作树，以 R3 五项问题为基线，检查主 Chat 默认链路、独立问财报、行情工具、证据回放及前端 SSE。使用场景仍未指定，分别按受控个人研究和对外投研评估。开发报告的操作步骤作为验收线索。 [开发更新报告](/Users/kaffy/Documents/TradingAgents/HKNA/update_report/update_187.md) · [第三轮评审](/Users/kaffy/Documents/TradingAgents/docs/reviews/chatbot_review_2026-11-07_r3.md)

## 1. 执行摘要

原五项反例均通过回归，Redis 跨进程准入已独立复测。新增两项 P0，半年报及 Q2 会检索年报，K 线可将缺失或非法末端价格变成已核验涨跌幅。另有三项 P1，裸代码冲突、纯年份估值和无时点缓存价仍有缺口。可用于带人工核对的个人研究，对外投研和自动决策暂缓验收。

## 2. 架构与调用链

```mermaid
flowchart LR
    U[主 Chat 用户输入] --> T[历史意图与报告期识别 R4-04]
    T --> I[证券主数据与上下文]
    I -->|单标的盘后| E[Tushare EOD 与结构化数值]
    I -->|通用研究或异动| M[行情与 K 线工具 R4-02 R4-05]
    I -->|问财报| G[共享财报准入]
    R[独立问财报 URL 与问题 R4-03] --> G
    G --> S[选择证券和报告期 R4-01]
    S --> D[检索报告证据与生成]
    M -->|仅状态和耗时| P[工具进度 SSE]
    M --> C[通用事实目录与代码渲染或异动模板]
    E --> B[助手消息、适用的证据快照及上下文]
    C --> B
    D -->|主 Chat| B
    D -->|独立问财报| O[API 结果]
    B -->|提交后| A[正文和卡片 SSE]
    B --> H[按归属和哈希回放]
```

主 Chat 可查询当前盘后及估值、工具报价和 K 线、解释指定财报，并回放部分结构化证据。原五项修复对已有反例有效。证券与日期由不同层分别检查，能追到某条事实或某份报告时，仍需验证原问题指向的证券、观察窗口和报告期是否一致。默认多 Agent 关闭。辩论、投票、跨 Agent 上下文截断在此次默认链路为 N/A，线上可选运行模式未提供可复查的实测结果，无法判断。 [默认模式](/Users/kaffy/Documents/TradingAgents/backend/app/core/config.py:113) · [多 Agent 配置](/Users/kaffy/Documents/TradingAgents/backend/app/core/config.py:273) · [快照回放](/Users/kaffy/Documents/TradingAgents/backend/app/services/chat_evidence.py:77)

| R3 | 本轮状态 | 证据与边界 |
|---|---|---|
| 01 显式后缀 | 原反例本地关闭 | 三类错误后缀拦截，有效后缀传到通用工具和独立问财报。URL 与问题里的裸代码冲突另见 R4-03。 [后缀回归](/Users/kaffy/Documents/TradingAgents/backend/tests/test_chat_review_r3.py:42) · [独立问财报回归](/Users/kaffy/Documents/TradingAgents/backend/tests/test_chat_review_r3.py:75) |
| 02 行情来源校验 | 原冲突反例通过，部分关闭 | 原错股、错币种、无身份和显式未来日期被拦。时点缺失、缓存状态丢失及 K 线端点有新复现。 [行情回归](/Users/kaffy/Documents/TradingAgents/backend/tests/test_chat_review_r3.py:117) |
| 03 历史估值及报告期 | 部分关闭 | 上轮日期格式用例不再调用最新网关。裸年份仍可漏判，半年报和 Q2 路由正确后仍会选错报告。 [历史回归](/Users/kaffy/Documents/TradingAgents/backend/tests/test_chat_review_r3.py:169) · [报告期路由回归](/Users/kaffy/Documents/TradingAgents/backend/tests/test_chat_review_r3.py:182) |
| 04 双标的 EOD | 原反例本地关闭 | 双标的澄清保留两个提及、不换当前标的，紧接的指代问题仍要求确认。 [双标的回归](/Users/kaffy/Documents/TradingAgents/backend/tests/test_chat_review_r3.py:202) |
| 05 SSE 工具进度 | 原反例本地关闭 | 状态投影移除原始摘要，未来报价和提交失败反例经 SSE 及前端组件回归通过。 [服务端投影](/Users/kaffy/Documents/TradingAgents/backend/app/agents/tool_progress.py:10) · [前端回归](/Users/kaffy/Documents/TradingAgents/frontend/src/tests/chatR3ToolProgress.test.js) |

## 3. 问题清单

| # | 严重度 | 维度 | 位置 | 问题描述 | 事实/推断 | 影响 | 修复建议 |
|---|---|---|---|---|---|---|---|
| R4-01 | P0 | A/B | `parse_explicit_report_type`、`resolve_report_selection` | “半年报”“半年度报告”命中年报子串，`Q2` 只约束年份 | 【事实】真实 Copilot 进入检索时使用了同年年报 ID | 【推断】可能用全年 ROE、利润或现金流回答上半年问题 | 共用结构化报告期，按报告类型和期末双约束 |
| R4-02 | P0 | B/D | `GetKlineSummaryTool.run`、`collect_financial_facts` | 过滤缺失价格后用剩余端点计算，却以最后一根原始 K 线作日期，且允许负的末端收盘价 | 【事实】合成缺值得到错期涨幅，负价得到 `-110%`，两者进入事实目录 | 【推断】异动、趋势及量化研究可能基于错误区间收益率 | 校验参与计算的日期和价格对，只对有效端点生成带起止日期的事实 |
| R4-03 | P1 | A/B | 独立问财报路由 | URL 与问题内的无后缀证券代码冲突时，仍按 URL 标的进入生成 | 【事实】ASGI 入口已复现调用，生成边界为替身 | 【推断】用户可能把 URL 标的的报告证据归给问题中的另一公司 | 统一解析问题中的证券引用，冲突时返回结构化澄清 |
| R4-04 | P1 | A/B | `requests_historical_decision`、EOD 路由 | 裸年份作为历史估值时间时漏拦 | 【事实】两种问法均调用当前 EOD，正文标明较新日期 | 【推断】用户将当前 PE 当作历史比较值 | 识别裸年份和英语表达，将时间意图作为下游必检字段 |
| R4-05 | P1 | B/C/D | `get_quote_optional`、`validate_market_data`、`StockAnomalySkill.run` | 缓存状态丢失，无观察日期的报价被收入事实，异动正文称为“当前价” | 【事实】实际适配器解包、工具、事实目录和主 Chat 异动路径均用替代数据复现 | 【推断】用户可能据缓存价判断实时变化，港股多币种卡片也缺可见币种 | 保留来源和新鲜度，限制无时点报价用途，统一渲染时点、状态和币种 |

### 证据定位与复现

**R4-01 · 半年报和 Q2 错选年报。** 同一公司、同一年分别准备年报和半年报。输入 `600519 2024年半年报 ROE是多少？` 或 `600519 2024年半年度报告 ROE是多少？` 时，解析器先命中年报，查询明确过滤为 `annual`。输入 `600519 2024Q2 ROE是多少？` 时，路由识别为报告期，但选择器没有提取季度约束，按期末倒序取到年报。前两种写法及季度写法都在真实选择器复现，半年报和 Q2 两种问法进一步确认真实 Copilot 将 `2024-12-31` 年报传入检索。数据库和检索结果使用替代数据，本轮未观察到模型回答具体 ROE。 [类型解析](/Users/kaffy/Documents/TradingAgents/backend/app/agent/report_context.py:96) · [期间排序](/Users/kaffy/Documents/TradingAgents/backend/app/agent/report_context.py:276) · [报告期意图](/Users/kaffy/Documents/TradingAgents/backend/app/services/research_availability.py:23) · [Copilot 检索](/Users/kaffy/Documents/TradingAgents/backend/app/agent/report_chat_copilot_agent.py:1519)

```python
text = text or ""
if "年报" in text or "年度报告" in text:
    return "annual"
if "半年报" in text or "中报" in text or "半年度报告" in text:
    return "semi"
```

**R4-02 · K 线收益率的端点错误。** 三根合成 K 线的收盘价为 `100、110、None`，日期依次为 `2024-06-27、2024-06-28、2024-07-01`。真实工具以 6 月 28 日的收盘价算出 `+10%`，事实目录却记为截至 7 月 1 日。把末根收盘价改为 `-10` 后，目录接受 `-110%`。时间顺序校验只作用于原始 K 线时间。价格列表丢掉空值后，端点与时间没有一起移动。 [端点计算](/Users/kaffy/Documents/TradingAgents/backend/app/agents/chat_tools/stock_tools.py:244) · [事实日期](/Users/kaffy/Documents/TradingAgents/backend/app/agents/chat_tools/stock_tools.py:268) · [目录取值](/Users/kaffy/Documents/TradingAgents/backend/app/agents/grounded_financial_answer.py:89)

```python
try:
    closes_f = [float(c) for c in closes if c is not None]
    first_c, last_c = closes_f[0], closes_f[-1]
    if len(closes_f) < 2 or first_c <= 0 or not all(math.isfinite(c) for c in (first_c, last_c)):
        raise ValueError("insufficient valid closes")
```

```python
"bars_count": len(bars),
"period_change_pct": round(pct_chg, 2) if pct_chg is not None else None,
"ts_code": ts_code, "provider": provider,
"as_of": dates[-1].isoformat() if dates[-1] else None,
"available_at": available.isoformat() if available else None,
```

**R4-03 · 独立问财报忽略问题内裸代码冲突。** 向 `/api/v1/stock/000001.SZ/report-chat` 提交 `300750 的 2024 年报 ROE`，路由返回 HTTP 200 并以 `000001.SZ` 调用替代生成器一次。将问题换成 `300750.SZ 的 2024 年报 ROE`，返回 HTTP 422，生成调用数为零。真实 HTTP 入口、认证依赖注入和证券主数据样本参与复现，未让模型生成实际报告结论。 [路由代码校验](/Users/kaffy/Documents/TradingAgents/backend/app/routers/report_chat.py:277) · [生成参数](/Users/kaffy/Documents/TradingAgents/backend/app/routers/report_chat.py:343)

```python
qualified = qualified_cn_codes(code) | qualified_cn_codes(body.question)
if qualified:
    if len(qualified) != 1 or not next(iter(qualified)).startswith(f"{symbol}."):
        raise ValueError("question and report security do not match")
    entities = await asyncio.wait_for(
```

**R4-04 · 历史 PE 裸年份漏拦。** 输入 `2024 600519 PE是多少？` 或 `600519 PE in 2024`，真实主 Chat 对每个问题均调用一次当前 EOD 网关，结果标记夹具日期 `2026-09-09`。同一入口输入上轮的 `2024年6月30日 600519 PE是多少？` 则正确拒绝，网关未被调用。裸年份缺少日期或“年”后缀，当前正则未匹配。 [历史门禁](/Users/kaffy/Documents/TradingAgents/backend/app/services/research_availability.py:44) · [EOD 路由条件](/Users/kaffy/Documents/TradingAgents/backend/app/agents/chat_orchestrator.py:1941)

```python
temporal_scope = re.search(
    r"(?<![0-9])20[0-9]{2}(?:\s*年|[-/.][0-9]{1,2}(?![0-9])|[0-9]{4}(?![0-9]))"
    r"|去年|前年|上季度|上个月|历史某日|\b(?:last year|last quarter|last month)\b",
    text, re.IGNORECASE,
)
```

**R4-05 · 缓存报价失去时点与新鲜度。** 用实际 Eastmoney 适配器解包合成响应，得到未携带观察时间的报价。将同一份数据分别装入新鲜和 `stale=True` 的 `QuoteResult`，适配层只保留报价和供应商，真实报价工具输出相同卡片，事实目录的 `period` 都为 `unspecified`。用过期结果进入真实主 Chat 异动技能，正文仍显示“当前价 123.45”，卡片 `asOf=null`。前端卡片展示价格和涨跌幅，未渲染币种或报价时间。本轮模拟供应商响应和缓存命中，实际缓存报价的覆盖率仍未知。 [行情适配器返回字段](/Users/kaffy/Documents/TradingAgents/backend/app/data/providers/eastmoney_provider.py:188) · [缓存结果](/Users/kaffy/Documents/TradingAgents/backend/app/services/stock_data_service.py:244) · [工具适配](/Users/kaffy/Documents/TradingAgents/backend/app/services/stock_data_service.py:500) · [日期检查](/Users/kaffy/Documents/TradingAgents/backend/app/services/market_data_provenance.py:78) · [异动模板](/Users/kaffy/Documents/TradingAgents/backend/app/agents/chat_skills/stock_anomaly_skill.py:113) · [卡片](/Users/kaffy/Documents/TradingAgents/frontend/src/components/chat/ChatResultCard.vue:12)

```python
try:
    r = self.get_quote(market, symbol)
    return {**r.data, "provider": r.provider} if r.http_status == 200 and r.data else None
except Exception as exc:
```

```python
tech_lines: list[str] = []
if quote.ok and quote.data:
    tech_lines.append(
        f"- 当前价 **{quote.data['price']}**，涨跌幅 {quote.data['change_pct']}"
    )
```

## 4. 评分卡与 Checklist

| 维度 | 得分 | 一句话理由 |
|---|---:|---|
| 逻辑链条 | 6/10 | 后缀与多标的澄清改善，报告期、独立入口标的冲突仍能带偏下游。 |
| A 股领域正确性 | 4/10 | 错股和币种反例已拦，报告期、收益率、历史估值和缓存价语义仍有错配。 |
| LLM 工程 | 7/10 | 工具进度和正文隔离有效，报告检索前仍可能选错源数据。 |
| 代码质量 | 7/10 | 有真实入口与跨端回归，时间及报告期规则仍分散，区间计算未校验日期价格对。 |
| 安全合规 | 7/10 | Redis 多进程门禁通过独立复测，PostgreSQL、部署配置及产品合规仍待验收。 |

| Checklist | 本轮结论 |
|---|---|
| A 架构、记忆和追溯 | 见调用链和关闭状态。双标的澄清及下一轮指代用例通过。通用事实与 EOD 证据可回放，完整报告原文、行情历史修订版本未包含在该快照。默认路径多 Agent 辩论与投票为 N/A，配置关闭。 |
| B 时点与复权 | 已知完整日期的历史估值拦截及未来行情用例通过，裸年份漏拦。通用 K 线标注请求复权方式，实际供应商因子版本、跨源口径和 PIT 数据仍待验证。 [事实口径](/Users/kaffy/Documents/TradingAgents/backend/app/agents/grounded_financial_answer.py:119) |
| B 财务口径、代码与规则 | EOD 样本将 PE 标为 TTM。报告期错选会影响 ROE、累计利润及现金流比较。扣非、平均净资产、累计转单季、退市和改名的真实覆盖未验。北交所通用报价和 K 线走不可用，港股缺币种时价格隐藏。交易执行为 N/A，范围是研究问答。涉及涨跌停、T+1、停牌、ST、新股及板块差异的回答需核实最新交易所规则，本轮无具体规则数值结论。 [估值标签](/Users/kaffy/Documents/TradingAgents/backend/app/agents/chat_orchestrator.py:1342) · [报价支持范围](/Users/kaffy/Documents/TradingAgents/backend/app/agents/chat_tools/stock_tools.py:43) · [报价币种](/Users/kaffy/Documents/TradingAgents/backend/app/agents/chat_tools/stock_tools.py:147) |
| B 合规 | 研究免责声明和既有投资建议门禁仍在。对外产品、明确买卖指令和目标价的全路由行为未做真实模型专项测试，投顾业务边界需结合产品模式核实最新规则。 [主 Chat 门禁](/Users/kaffy/Documents/TradingAgents/backend/app/agents/chat_orchestrator.py:1902) · [财报门禁](/Users/kaffy/Documents/TradingAgents/backend/app/agent/report_chat_copilot_agent.py:1256) |
| C Prompt、工具、结构化和幻觉 | 通用事实 JSON 校验及工具进度过滤通过旧反例。工具存在超时与降级，供应商和工具数据进入事实前仍需完善时间与数值校验。真实模型抗注入、非量化忠实度和供应商实际限流未验。 [事实契约](/Users/kaffy/Documents/TradingAgents/backend/app/agents/grounded_financial_answer.py:134) · [进度投影](/Users/kaffy/Documents/TradingAgents/backend/app/agents/tool_progress.py:10) |
| C/D 缓存、流式、并发、日志和依赖 | SSE 提交后发布与 Redis 跨进程准入有本轮实测，Redis 测试使用真实 Lua 和本地测试客户端，未涉及线上配置。缓存时点有新问题。成本按请求准入，未独立验证模型 token 账单。全仓密钥历史、PII 日志、干净安装、依赖漏洞和真实 PostgreSQL 未纳入本轮实测。 [准入实现](/Users/kaffy/Documents/TradingAgents/backend/app/services/report_generation_budget.py:46) |

## 5. 优先修复路线

1. **统一报告期解析。** 在识别“半年报”“半年度报告”和 `Q2` 后生成统一的 `report_type` 和 `period_end`，报告选择、缓存及回放使用同一对象。指定报告期没有匹配文档时返回不可用。验收应同时放入年报和半年报，检查进入实际检索的报告 ID。
2. **重做 K 线端点约束。** 用带日期的收盘价记录保留端点。区间端点缺失、布尔值、非有限数、非正价时拒绝计算或明确缩短区间并更新日期。证据应包含起止日期及参与计算的两笔价格，测试覆盖停牌缺值、重复日期和日期与数值错配。
3. **核对报告问题内的证券。** 对可明确识别的裸代码和完整代码统一解析，再与 URL 标的比较。先区分证券代码、报告 ID 和其他数值，冲突时返回结构化错误且生成调用数为零。
4. **将历史意图传给数据层。** 统一处理中英文的裸年份、完整日期和相对时间，区分历史估值和已披露报告期。当前 EOD 路由遇历史或无法确认的目标时间时，拒绝或澄清。回归从输入到网关调用次数。
5. **补齐报价时效契约。** 在工具适配层保留 `observed_at`、`available_at` 和 `stale` 等字段。过期缓存只能作为明确标注的历史参考，无观察时间时隐藏价格与涨跌幅或标记无法确认。卡片和异动正文复用同一渲染逻辑，明确展示币种和时点。

K 线端点校验示意，选择以请求窗口的首末有效交易记录为约束。

```python
start_bar, end_bar = bars[0], bars[-1]
start_close = parse_positive_close(start_bar)
end_close = parse_positive_close(end_bar)
if start_close is None or end_close is None:
    return unavailable("MARKET_DATA_ENDPOINT_UNAVAILABLE")

return interval_return_fact(
    start_date=start_bar.observed_at,
    end_date=end_bar.observed_at,
    start_close=start_close,
    end_close=end_close,
)
```

## 6. 验证与待核实

| 验证项 | 本轮结果 |
|---|---|
| 后端 | 独立复跑 44 个文件、834 项通过，其中三轮加固子集 90 项通过，已包含在总数中。开发报告的 46 个文件、882 项作为开发侧结果单列。 |
| 前端和构建 | 7 个文件、108 项通过。生产构建通过，Vite CJS 和大包体积提示仍在。 |
| Redis | 本机隔离 Redis、私有套接字和独立进程通过全局并发拒绝、取消后释放及小时配额检查。测试替换 Redis 客户端获取函数以连接临时实例，保留真实准入逻辑和 Lua，未使用生产 Redis。 |
| PostgreSQL 和迁移 | `u9v0w1x2y3z4` 为唯一 head，前序版本至该 head 的离线 SQL 升降级通过。当前环境未取得可用隔离 PostgreSQL，行锁、快照触发器和跨账号实际回放待验。 |
| 反例 | 五项问题均使用当前代码与替代边界复现，未调用真实模型或外部行情服务。 |
| 工作树 | `git diff --check` 通过。本轮只新增复评报告与复现记录，未改业务源码、部署或应用迁移。 |

- 隔离 PostgreSQL 核对同会话并发提交、跨账号证据请求、快照更新拒绝和删除级联。打包检查应同时包含当前迁移及前序版本。 [当前迁移](/Users/kaffy/Documents/TradingAgents/backend/alembic/versions/2026_11_07_0001_chat_evidence_snapshots.py:6) · [前序迁移](/Users/kaffy/Documents/TradingAgents/backend/alembic/versions/2026_10_27_0001_english_translations.py:5)
- 用真实供应商样本核对观察时点、缓存新鲜度、币种、证券及复权版本。按部署配置验证可选运行模式、真实浏览器及供应商取消。历史行情和披露修订数据验证通过后再评估开放历史时点评估。
- 新反例、测试集合和观测边界见复现记录。 [第四轮复现与验证清单](/Users/kaffy/Documents/TradingAgents/docs/reviews/chatbot_review_2026-11-07_r4_reproductions.json)
