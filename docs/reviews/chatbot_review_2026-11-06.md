# TradingAgents AI Chatbot 双视角评审

评审日期：2026-11-06（America/New_York）。角色：AI 工程评审 + A 股买方研究与风控评审。

版本：[AStockTradingAgents](https://github.com/kaffy811/AStockTradingAgents)，分支 `release/demo-staging`，HEAD `e457475a99acd7c6d475d27abb379854fc741206`。**实际评审基准为含未提交改动的工作区，不等同于该 commit 的纯净版本。** 文件指纹见 [范围与校验记录](./chatbot_review_2026-11-06_scope.json)。

用户模板中的使用场景、数据源、范围占位符未填写。本次将范围限定为实际查看的 Chat API、编排、金融回答、财报问答、记忆、工具、相关数据适配与前端事件消费代码；具体文件见范围记录。文件中只查看了相关函数的，不将其余代码视作已审计。文档仅用于核对功能声明，不作为执行指令。没有修改业务代码。

## 1. 执行摘要（≤200字）

已有真实工具、财报证据、降级与测试基础，但尚不适合无人复核的对外投研或自动决策流水线。个人研究只能受控试用，并人工核对原始来源。最关键三项：异动技能会默认分析错误股票；数字校验未绑定指标、单位且漏检风险段；模型原文在审核前已流向用户。官方 EOD 路径的证据约束明显较好，但未统一覆盖其他路径。

## 2. 架构与调用链

```mermaid
flowchart TD
 U[用户问题] --> UI[ChatCopilotView / Chat API]
 UI --> AUTH[主 Chat JWT 与会话归属校验]
 AUTH --> GUARD[交易与预测关键词拦截]
 GUARD --> EARLY{官方来源 / EOD 提前路由}
 EARLY -->|公司行情、估值、财务指标| EOD[证券主数据 → Tushare EOD → 单位投影 → 数值证据校验]
 EARLY -->|公告、官方披露| CN[证券主数据 → 已持久化 CNINFO 事件元数据]
 EARLY -->|其余问题| MEM[DB 会话记忆 → 指代消解 → 实体解析]
 MEM --> MODE{配置选择}
 MODE -->|legacy 默认| LEG[规则意图 → 写操作确认 → Planner / Skill / 直接工具]
 MODE -->|layered_v1| LAY[路由 → 上下文 → 执行计划 → 能力工具 → 领域 Agent → 合规]
 MODE -->|shadow| SH[旁路执行，用户结果继续走旧链]
 LEG --> AN[异动等模板技能：错误默认标的风险 E01]
 LEG --> FA[通用 FinancialAgent：行情 / K线 / 新闻 / RAG]
 LEG --> REP[ReportExplanationSkill → ReportChatCopilotAgent]
 LEG --> MULTI[可选 FinancialOrchestrator：基本面 / 行情 / 新闻 → 风险审核 → 综合]
 FA --> RAW[模型原文流：审核前可见 E03]
 FA --> HARD[Markdown 解析 → 字符级数字检查 E02 → 最终回答]
 REP --> RAG[报告选择 → 证据检索 → 结构化字段 / 代码派生事实 → LLM → 引用与数字检查]
 EOD --> SAVE[最终文本 / 卡片 / 工具事件保存]
 CN --> SAVE
 AN --> SAVE
 HARD --> SAVE
 RAG --> SAVE
 MULTI --> SAVE
 LAY --> SAVE
 SAVE --> OUT[前端显示；证据元数据压缩丢失风险 E10]
 U --> RAPI[独立 report-chat API：无用户鉴权 E06]
 RAPI --> REP
```

**实际能力及边界：**

| 能力 | 实际实现与评价 |
|---|---|
| 公司行情、估值、财务指标 | 当前提前路由可从 Tushare EOD 确定性展示最近可用数据，标注非实时，PE TTM 等有字段名与单位；不是完整估值判断。入口 `_handle_stock_eod_research`，`chat_orchestrator.py:1232`。 |
| 官方事件、公告与部分财报问题 | 从已持久化 CNINFO 记录展示标题、日期、官方链接。命中官方财报路径时明确返回 `REPORT_RAG_EVIDENCE_NOT_RENDERED`，只能确认元数据，不能概括为已分析报告正文（同文件 `:1164`）。 |
| 财报正文问答与多公司比较 | 专门技能使用报告选择、Report RAG、结构化提取和代码派生事实；比较适配检查期间、单位、会计范围。数据/索引不足时有降级。真实覆盖率、财报表格抽取正确率本次未验证。 |
| 自选股、历史报告、加入自选、创建比较、生成分析任务 | 主 Chat 提供相关工具与确认流程。报告创建通过 `execute_create_analysis_run` 启动 `RealtimeAnalysisRunner`，不是交易下单。生成任务深层子分析器没有全部审计，不能据此保证生成报告正确。 |
| 多轮会话 | 主 Chat 有 DB 记忆和指代消解；独立问财报有 Redis 同股票记忆。存在事务回滚、租户隔离和缓存上下文缺口（E06–E09）。 |
| 行业、资金、情绪与异动研究 | 工具及模板代码存在，但当前来源治理会拒绝部分行业/主题问题；不能把注册工具数量等同于可交付能力。异动模板尤其存在错误标的风险（E01）。 |
| 多 Agent、LangGraph、辩论投票 | 默认 Chat 是规则分发，部分回答用 LLM，不是所有请求都跑 LangGraph。可选多 Agent 是并行收集后审核/综合；已查看的主 Chat 路径未见多空辩论或投票。LangGraph 报告图另有 `AnalysisState` 和字典合并 reducer，不能当作 Chat 默认状态机。辩论/投票：**N/A，该调用链未实现这种机制**。 |

**信息是否会丢失：** Planner 逐步累加事件/卡片后拼接回答；通用回答将 Markdown 正则解析后截取摘要、分析和风险点，未用强制结构化生成保证字段完整；LLM fallback 只取少量工具/资料摘要。财报问答会将证据压缩后送模，同时保留 canonical map 作复核；代码存在补充结构化操作数的机制，但完整覆盖率未实测。生成报告协调器的子摘要和总体提示也有限长。以上均不能保证“每个结论均有对应证据”。EOD 的字段级证据优于通用回答的文本数字匹配。

## 3. 问题清单（按严重度排序）

P0 表示存在直接产生错误研究/投资事实的通路，并非宣称已发生真实资金损失。P1 为功能错误或明显不可靠；P2 为工程/性能问题。本表位置链接与下方 E 编号证据对应，每段摘录均不超过五行。

| # | 严重度 | 维度 | 位置 | 问题描述 | 事实/推断 | 影响 | 修复建议 |
|---|---|---|---|---|---|---|---|
| 1 | P0 | A/B | E01，StockAnomalySkill.run | 无代码的公司名称问题不使用已解析实体，默认查 `688146`。 | 【事实】技能级复现：上下文为宁德时代 `300750`，实际工具请求及回答为中船特气。 | 对另一家公司作研究，结论对象错误。 | 删除默认证券；消费唯一规范实体；未解析/歧义时必须澄清。 |
| 2 | P0 | A/B/C | E02，数字与文本后处理 | 将“数字出现过”当作“财务事实被证实”，允许子串匹配、剥离百分号；`risk_points` 未纳入该数值检查。另有“推测为”改成“工具数据显示”的错误确定性升级。 | 【事实】仅给现价20元和代码600519，`ROE20%`、`净利润600亿元`通过；风险段99%也保留。 | LLM 生成的数字可冒充财务证据；结论与指标、单位、期间脱钩。 | 用类型化事实和逐断言 evidence_id 校验；所有对外字段统一校验；不得靠换词修复事实。 |
| 3 | P0 | B/C | E03，FinancialAgent.run / SSE | `answer_delta` 在最终财务/合规/证据校验前发出，前端立即显示。 | 【事实】假模型“建议买入，ROE99%”出现在 delta；最终修正不撤销已送达内容。 | 用户、日志或下游可消费未审核事实和交易指令。 | 模型草稿隔离；仅流式发送已审核片段，或只流进度、审核完成后发正文。 |
| 4 | P1 | B/A | E04，EOD / FreshnessReviewAgent | EOD 不接收分析截止时点；财务按 `end_date` 取最新，投影中未保留 `ann_date`；通用 RAG 时效检查不拒绝未来披露。前复权 K线也未绑定历史快照。 | 【事实】未来日期2099年的合成资料得到 high/approved；【推断】用于历史时点决策会引入前视风险。尚不能断言已有回测被污染。 | 无法证明历史时点可知性；披露日、报告期与抓取时间混用。 | 显式 analysis_as_of，按披露可得时间筛选与版本化；历史查询未支持时拒答；保留复权基准与生效日期。 |
| 5 | P1 | B | E05，_to_ts_code / infer_exchange | 将所有9开头CN代码归沪市，`920002`得到`.SH`；EOD gateway 又自行从裸代码重建后缀。 | 【事实】本地函数复现；北交所官方已有920号段规则。 | 北交所查询失败或数据请求市场错误。 | 统一证券主数据实体与完整 ts_code，禁止不同层反复猜后缀；覆盖新旧代码有效期。 |
| 6 | P1 | A/D | E06，独立report-chat与_mem_key | 独立API无用户鉴权，客户端可指定session_id；Redis记忆键无user_id，并截断session_id。 | 【事实】两个前64字符相同的不同session生成相同键；【推断】知道/控制相同键可污染或借回答间接泄漏他人上下文。未做真实跨用户攻击。 | 多租户隔离不足，记忆污染与潜在隐私泄漏。 | 服务端签发并鉴权会话，强制owner检查；键包含tenant/user/完整session/证券。 |
| 7 | P1 | A/C/D | E07，make_cache_key / 问财报prompt | 生成使用历史追问，但答案缓存键不含历史摘要/版本、用户或top_k。 | 【事实】生成输入与键的依赖不一致；【推断】同报告、同追问在不同历史中可命中其他上下文答案。 | 错误继承比较基准；可能复用包含私人问题背景的答案。 | 共享缓存只存公开原始证据；会话答案缓存增加所有语义依赖或禁用。 |
| 8 | P1 | C/D | E08，限流 | 匿名API优先用客户端session分桶，换session即可换额度；Redis异常放行。入口还直接读取转发IP头。 | 【事实】同IP更换session生成不同桶；【推断】公网可绕过成本限制。网关是否重写转发头未核实。 | API成本滥用、并发耗尽；不能视为有效公网限流。 | 使用已鉴权用户+受信任IP+全局预算，叠加并发上限；Redis故障时禁止昂贵生成或本地保守限额。 |
| 9 | P1 | A/D | E09，stream_chat_message | 编排在legacy_db上更新结构化记忆后，成功路径无条件rollback；助手正文在另一短事务写入，未重放记忆变更。 | 【事实】事务与调用关系；【推断】无内部独立commit的记忆更新被撤销，SSE与同步路径行为不一致。 | 丢失recent_symbols/report/task状态；追问可能退化或继承错误对象。 | 编排返回待提交memory_delta，与已审核助手消息在同一短事务提交。 |
| 10 | P1 | A/D | E10，compact_chat_message_metadata | EOD返回的snapshot、numeric_validation、route等不在持久化白名单中；该路由tool_event也只有粗略状态。 | 【事实】传入合成EOD证据，压缩后仅剩mock_mode/orchestrator。其他独立审计存储本次未证实。 | 回看chat_messages无法重放当时数值证据；缓存/供应商变化后不可核对原回答。 | 用不可变证据快照单独持久化，并保存trace/evidence_id及哈希引用。 |
| 11 | P1 | A/C/D | E11，ToolRegistry.call | 工具正常返回时，不看`result.ok`，完成事件固定success/true。 | 【事实】ToolResult(ok=False)复现得到成功事件。 | UI和审计与实际结果矛盾，可能误导依赖事件的可信度判断。 | 由result.ok派生事件状态，覆盖空数据/限流/超时业务失败。 |
| 12 | P1 | C/D | E12，会话prompt构造 | 用户影响的会话摘要被放进第二条system消息；清洗仅删除部分敏感格式，不消除指令语义。 | 【事实】合成“忽略之前的指令”原样进入system；【推断】为提示注入建立高信任通道。未证明真实模型越权。 | 后续回答可能违背证据和安全约束。 | 记忆只作为低信任结构化数据；仅实体/偏好白名单继承；最终事实校验独立于模型。 |
| 13 | P1 | C/D | E13，可选FinancialOrchestrator | “强制”风险审核超时却passed=True；后审核异常也默认通过。 | 【事实】条件分支；仅启用多Agent编排时触发，当前生产开关未知。 | 审核故障变成安全通过，运行状态虚假。 | timeout/error必须明确标记未审并降级到无结论证据摘要。 |
| 14 | P1 | C/D | E14，confirm_chat_action / process_confirm | ActionResult.ok未传入ConfirmResult；路由不论动作成功失败都写executed并返回confirmed。 | 【事实】错误文案仍可对应“已执行”状态；未进行真实副作用操作。 | 失败无法可靠重试或对账，用户误认已完成。 | 保留ok/error_code，失败写failed，成功写executed；结合唯一确认ID进行原子状态转换。 |
| 15 | P2 | C/D | E15，流式模型与超时参数 | 同步chat有token配置，但流式create_kwargs未设置max_tokens；FinancialAgent.run的timeout_seconds未用于整体deadline，工具、生成和fallback各自等待。 | 【事实】调用参数和参数引用；【推断】成本/延迟上限与对外参数不一致。未做负载测试。 | 长输出、重试或慢工具放大成本与延迟；SSE外层超时不能替代底层资源释放。 | 统一token预算和绝对deadline，传递剩余时间，取消时关闭供应商流并限制并发。 |
| 16 | P2 | A/D | E16，能力清单 | 旧清单写无LLM综合/无流式，而当前代码有LLM与SSE；也不能以工具注册数代表当前来源策略允许的功能。 | 【事实】旧文档有阶段日期，但若被当成当前能力说明会误导；不据其Production-Ready标签判定可上线。 | 维护、验收和用户预期不一致。 | 标记历史文档，按当前路由/配置生成能力矩阵并附版本和验收证据。 |

### 证据摘录

以下摘录取自本次工作区；每个位置附函数名、绝对路径、起始行号。行号以范围记录中的文件指纹为准。

#### E01

[backend/app/agents/chat_skills/stock_anomaly_skill.py:71](/Users/kaffy/Documents/TradingAgents/backend/app/agents/chat_skills/stock_anomaly_skill.py:71) — `StockAnomalySkill.run`

```python
        resolve = await context.tool_registry.call(
            "resolve_stock_tool", context.db,
            event_callback=context.event_callback,
            query=hint.get("query", "688146"),
            market=hint.get("market", "CN"),
```

[backend/app/agents/chat_skills/stock_anomaly_skill.py:80](/Users/kaffy/Documents/TradingAgents/backend/app/agents/chat_skills/stock_anomaly_skill.py:80) — `StockAnomalySkill.run`

```python
        else:
            stock = {
                "market": hint.get("market", "CN"),
                "symbol": hint.get("symbol", "688146"),
                "name": hint.get("name", "未知股票"),
```

#### E02

[backend/app/agents/financial_agent.py:1433](/Users/kaffy/Documents/TradingAgents/backend/app/agents/financial_agent.py:1433) — `_token_in_evidence`

```python
def _token_in_evidence(token: str, evidence: str) -> bool:
    if token in evidence:
        return True
    try:
        value = float(token.rstrip("%"))
```

[backend/app/agents/financial_agent.py:1450](/Users/kaffy/Documents/TradingAgents/backend/app/agents/financial_agent.py:1450) — `_remove_unsupported_numbers`

```python
    evidence = _evidence_blob(final_answer)
    unsupported: set[str] = set()
    for attr in ("summary", "analysis", "business_analysis", "market_analysis", "linkage_analysis"):
        text = getattr(final_answer, attr, "") or ""
        for token in _numeric_tokens(text):
```

[backend/app/agents/chat_llm_answerer.py:34](/Users/kaffy/Documents/TradingAgents/backend/app/agents/chat_llm_answerer.py:34) — `_BANNED_PHRASES`

```python
    # Problem D: ban "假设为" / "推测为" financial completions
    ("假设为年报分红", "工具未提供完整公告依据，无法确认分配年度"),
    ("假设为年报", "工具数据未明确报告年度"),
    ("假设为", "工具未提供该数据依据"),
    ("推测为", "工具数据显示"),
```

#### E03

[backend/app/agents/financial_agent.py:1166](/Users/kaffy/Documents/TradingAgents/backend/app/agents/financial_agent.py:1166) — `FinancialAgent.run / _consume_stream`

```python
                    elif ctype == "answer" and content:
                        answer_chunks.append(content)
                        await _emit("answer_delta", {"delta": content})
```

[backend/app/agents/chat_streaming.py:373](/Users/kaffy/Documents/TradingAgents/backend/app/agents/chat_streaming.py:373) — `stream_chat_message / _emit`

```python
                        _realtime_answer_delta_emitted[0] = True
                    # C25: track sentinel events so finally-block can fill gaps
                    # C26: sanitize all final_answer payloads before emitting
                    if event_type in ("final_answer", ETYPE_FINAL_ANSWER):
                        payload = sanitize_financial_answer(payload)
```

[frontend/src/utils/chatReducer.js:264](/Users/kaffy/Documents/TradingAgents/frontend/src/utils/chatReducer.js:264) — `ui_answer_delta handler`

```javascript
    case 'ui_answer_delta':
      message.answerContent = (message.answerContent ?? '') + (uiEvent.content ?? '')
      message.content       = message.answerContent
      break
```

#### E04

[backend/app/services/tushare_eod_gateway.py:202](/Users/kaffy/Documents/TradingAgents/backend/app/services/tushare_eod_gateway.py:202) — `TushareEodGateway.get_company_snapshot`

```python
            "financial": self._run(
                "fina_indicator", lambda: self.client.get_fina_indicator(ts_code),
                lambda df: _module("fina_indicator", _latest_row(df, "end_date"), "end_date", {
                    "eps": "CNY_per_share", "bps": "CNY_per_share", "roe": "%", "roe_waa": "%",
                    "roa": "%", "roic": "%", "grossprofit_margin": "%", "netprofit_margin": "%",
```

[backend/app/agents/chat_rag/review_agents.py:86](/Users/kaffy/Documents/TradingAgents/backend/app/agents/chat_rag/review_agents.py:86) — `FreshnessReviewAgent.review`

```python
                if ts.tzinfo is None:
                    ts = ts.replace(tzinfo=timezone.utc)
                age_days = (now - ts).days

                if doc.source_type == "news" and age_days > self._NEWS_STALE_DAYS:
```

[backend/app/services/stock_data_service.py:483](/Users/kaffy/Documents/TradingAgents/backend/app/services/stock_data_service.py:483) — `StockDataService.get_kline_for_agent`

```python
        symbol: str,
        limit: int = 120,
        period: str = "daily",
        adjust: str = "qfq",
    ) -> list[dict]:
```

#### E05

[backend/app/datasource/tushare_client.py:105](/Users/kaffy/Documents/TradingAgents/backend/app/datasource/tushare_client.py:105) — `_to_ts_code`

```python

    if m == "CN":
        # 按首位数字判断交易所
        if s.startswith(("6", "9")):
            return f"{s}.SH"
```

[backend/app/services/security_entity_resolver.py:149](/Users/kaffy/Documents/TradingAgents/backend/app/services/security_entity_resolver.py:149) — `infer_exchange`

```python
def infer_exchange(market: str, symbol: str) -> str:
    market = (market or "").upper()
    symbol = str(symbol or "")
    if market == "CN":
        if symbol.startswith(("6", "5", "9")):
```

#### E06

[backend/app/routers/report_chat.py:286](/Users/kaffy/Documents/TradingAgents/backend/app/routers/report_chat.py:286) — `report_chat`

```python
    # ── 2. Rate limiting ──────────────────────────────────────────────────────
    client_ip = _get_client_ip(request)
    rl_result = await check_rate_limit(
        user_id=None,        # no auth in this router; extend when auth is wired
        session_id=body.session_id,
```

[backend/app/agent/report_chat_session_memory.py:29](/Users/kaffy/Documents/TradingAgents/backend/app/agent/report_chat_session_memory.py:29) — `_mem_key`

```python
def _mem_key(session_id: str, ts_code: str) -> str:
    """Deterministic Redis key for this session+stock pair."""
    # Normalise ts_code to uppercase
    return f"{_KEY_PREFIX}:{session_id[:64]}:{ts_code.upper()}"
```

[backend/app/main.py:151](/Users/kaffy/Documents/TradingAgents/backend/app/main.py:151) — `router registration`

```python
app.include_router(compat_router)          # /api/v1/modules, /api/v1/stock/{code}/...
app.include_router(report_discovery_router)  # /api/v1/stocks/{market}/{code}/reports/discover
app.include_router(report_rag_router)        # /api/v1/stocks/{market}/{code}/reports/{id}/chunk|embed|rag
app.include_router(report_chat_router)       # /api/v1/stock/{code}/report-chat
```

#### E07

[backend/app/agent/report_chat_cache.py:66](/Users/kaffy/Documents/TradingAgents/backend/app/agent/report_chat_cache.py:66) — `make_cache_key`

```python
    from app.core.config import settings
    version = settings.report_chat_cache_version or _CACHE_VERSION
    qh = _question_hash(normalized_question)
    fh = _filters_hash(report_types, years, report_id)
    return f"rc:{version}:{intent_type}:{ts_code}:{qh}:{fh}"
```

[backend/app/agent/report_chat_copilot_agent.py:1745](/Users/kaffy/Documents/TradingAgents/backend/app/agent/report_chat_copilot_agent.py:1745) — `ReportChatCopilotAgent._do_chat / prompt construction`

```python
            f"\n结构化财务字段（structured_financial_data）：\n{json.dumps(model_structured_financial_data, ensure_ascii=False, default=str)}\n"
            f"\n后端确定性派生事实（derived_facts）：\n{json.dumps(model_derived_facts, ensure_ascii=False, default=str)}\n"
            "\nreview_audit：将在模型输出后由系统审核；模型不得假设审核通过。\n"
            f"{memory_section}"
            f"\n已接入财报证据（evidence，共 {len(compacted_chunks)} 条）：\n"
```

#### E08

[backend/app/services/rate_limit_service.py:43](/Users/kaffy/Documents/TradingAgents/backend/app/services/rate_limit_service.py:43) — `_make_bucket_key`

```python
    if user_id is not None:
        return f"u:{user_id}"
    if session_id:
        return f"s:{session_id[:32]}"  # truncate long session IDs
    if ip:
```

[backend/app/services/rate_limit_service.py:97](/Users/kaffy/Documents/TradingAgents/backend/app/services/rate_limit_service.py:97) — `check_rate_limit`

```python
        return RateLimitResult(
            allowed=True,
            limit_minute=limit_min,
            limit_hour=limit_hr,
            remaining_minute=limit_min,
```

#### E09

[backend/app/agents/chat_streaming.py:400](/Users/kaffy/Documents/TradingAgents/backend/app/agents/chat_streaming.py:400) — `stream_chat_message / _orchestrate`

```python
                    result = _result_ref[0] = await asyncio.wait_for(
                        asyncio.shield(legacy_task),
                        timeout=_ORCHESTRATION_TIMEOUT_SECONDS,
                    )
                    await legacy_db.rollback()
```

[backend/app/agents/chat_memory.py:176](/Users/kaffy/Documents/TradingAgents/backend/app/agents/chat_memory.py:176) — `apply_memory_updates`

```python
        stmt = (
            update(ChatSession)
            .where(
                ChatSession.id == session_id,
                ChatSession.user_id == user_id,
```

[backend/app/agents/chat_streaming.py:543](/Users/kaffy/Documents/TradingAgents/backend/app/agents/chat_streaming.py:543) — `stream_chat_message / assistant persistence`

```python
            final_mid = await _run_short_db_operation(
                "chat_stream.assistant_message",
                lambda op_db: _save_assistant_message_id(
                    op_db,
                    session_id=session_id,
```

#### E10

[backend/app/services/chat_service.py:418](/Users/kaffy/Documents/TradingAgents/backend/app/services/chat_service.py:418) — `compact_chat_message_metadata`

```python
        "orchestrator": raw.get("orchestrator", "c8_memory_audit"),
    }
    for key in _COMPACT_METADATA_KEYS:
        if key in raw and raw.get(key) is not None:
            compact[key] = raw.get(key)
```

[backend/app/services/chat_service.py:544](/Users/kaffy/Documents/TradingAgents/backend/app/services/chat_service.py:544) — `save_assistant_message`

```python
    if extra_metadata:
        base_meta.update(extra_metadata)
    base_meta = compact_chat_message_metadata(base_meta)

```

#### E11

[backend/app/agents/chat_tools/registry.py:73](/Users/kaffy/Documents/TradingAgents/backend/app/agents/chat_tools/registry.py:73) — `ToolRegistry.call`

```python
            await safe_emit(event_callback, "tool_completed", {
                "tool_name": tool_name,
                "status": "success",
                "ok": True,
                "duration_ms": duration_ms,
```

#### E12

[backend/app/services/conversation_memory_service.py:626](/Users/kaffy/Documents/TradingAgents/backend/app/services/conversation_memory_service.py:626) — `build_llm_messages_with_memory`

```python
            messages.append({
                "role": "system",
                "content": (
                    "【会话记忆】以下是本次会话的上下文摘要，仅用于理解代词指代和会话连续性。"
                    "涉及价格/财务/估值/新闻等实时数据时，必须重新调用工具或声明数据时效性，"
```

[backend/app/services/conversation_memory_service.py:100](/Users/kaffy/Documents/TradingAgents/backend/app/services/conversation_memory_service.py:100) — `_sanitize_for_summary`

```python
def _sanitize_for_summary(text: str) -> str:
    """Strip sensitive/internal content before saving as summary or snippet."""
    for pattern in _SUMMARY_STRIP_PATTERNS:
        text = pattern.sub("", text)
    # Collapse whitespace
```

#### E13

[backend/app/agents/orchestrator/financial_orchestrator.py:248](/Users/kaffy/Documents/TradingAgents/backend/app/agents/orchestrator/financial_orchestrator.py:248) — `FinancialOrchestrator.run_stream`

```python
        except asyncio.TimeoutError:
            log.warning("Orchestrator: risk_review timed out — using permissive default")
            from app.agents.orchestrator.schemas import make_risk_review_result  # noqa: PLC0415
            risk_review = make_risk_review_result(
                passed=True, blocked=False,
```

#### E14

[backend/app/routers/chat.py:427](/Users/kaffy/Documents/TradingAgents/backend/app/routers/chat.py:427) — `confirm_chat_action`

```python
    # Mark confirmation as executed or failed
    executed_iso = datetime.now(timezone.utc).isoformat()
    await chat_service.update_confirmation_status(
        db, pending_msg.id, "executed",
        extra={"executed_at": executed_iso},
```

[backend/app/agents/chat_orchestrator.py:2547](/Users/kaffy/Documents/TradingAgents/backend/app/agents/chat_orchestrator.py:2547) — `process_confirm`

```python
    return ConfirmResult(
        answer=result.answer,
        tool_events=result.tool_events,
        cards=result.cards,
    )
```

#### E15

[backend/app/llm/deepseek_client.py:276](/Users/kaffy/Documents/TradingAgents/backend/app/llm/deepseek_client.py:276) — `DeepSeekClient._stream_generator`

```python
                create_kwargs: dict = {
                    "model":    target_model,
                    "messages": messages,
                    "stream":   True,
                }
```

[backend/app/agents/financial_agent.py:491](/Users/kaffy/Documents/TradingAgents/backend/app/agents/financial_agent.py:491) — `FinancialAgent.run signature`

```python
        output_language: str = "zh-CN",
        event_callback: Callable | None = None,
        request_id: str | None = None,
        timeout_seconds: float = 45.0,
    ) -> AgentResponse:
```

[backend/app/agents/financial_agent.py:1171](/Users/kaffy/Documents/TradingAgents/backend/app/agents/financial_agent.py:1171) — `FinancialAgent.run generation timeout`

```python

            await asyncio.wait_for(_consume_stream(), timeout=_LLM_TIMEOUT)
```

#### E16

[docs/chat_agent_capability_manifest.md:193](/Users/kaffy/Documents/TradingAgents/docs/chat_agent_capability_manifest.md:193) — `Known Limitations`

```markdown
2. **No LLM synthesis** — Answers are template-assembled from tool data, not LLM-generated prose.
3. **CN market focus** — News, industry, and kline tools optimized for A-shares; HK/US have reduced coverage.
4. **Memory is session-scoped** — No cross-session memory persistence.
5. **Planner MAX_STEPS = 5** — Plans longer than 5 steps are truncated.
6. **No streaming** — Chat messages return synchronously (SSE is analysis-only).
```

[backend/app/agents/chat_llm_answerer.py:257](/Users/kaffy/Documents/TradingAgents/backend/app/agents/chat_llm_answerer.py:257) — `generate_answer`

```python
    llm = get_llm_client()

    def _call_llm() -> str:
        return llm.chat_flash(messages, temperature=0.3)

```


## 4. 评分卡

评分是本次静态评审与定向复现的专业判断，不是全量测试覆盖率或生产SLA。

| 维度 | 得分(1–10) | 一句话理由 |
|---|---:|---|
| 逻辑链条 | 4 | 路由可读、部分字段有证据，但实体跨层失配、记忆提交及证据持久化断裂。 |
| A股领域正确性 | 4 | EOD有TTM/单位约束和报告期，比较有口径检查；错误标的、北交所后缀、PIT及语义数字校验未过关。 |
| LLM工程 | 5 | 有超时、降级、RAG与结构化承载，但审核前输出、多路径标准不一、弱解析与成本约束仍明显。 |
| 代码质量 | 5 | 测试与锁文件是优点；大型多阶段编排、重复解析与不一致状态影响可维护性。 |
| 安全合规 | 3 | 主Chat鉴权与确认存在；独立接口隔离、成本控制与提示信任边界不足，不能靠免责声明证明合规。 |

### Checklist逐项结论

| 检查项 | 结论 |
|---|---|
| A 调用链 | 已画；提前路由、legacy、layered、shadow和独立问财报不能混为一条链。 |
| A 多Agent状态/截断 | 有SkillContext、dataclass/Pydantic结果、事件与文本摘要；部分阶段只拼文本/摘要，不能保证保留所有限制；E01/E09/E10为实际断点。 |
| A 辩论/投票 | N/A：已查看Chat主链是分发、并行采集和审核综合，没有该机制；未审计的下游函数无法判断。 |
| A 多轮股票/日期 | 部分支持指代和同股票键隔离；跨用户、缓存历史和SSE提交有缺口。MemoryContext也无统一analysis_as_of约束。 |
| A 结论追溯 | EOD较好；Report RAG存在本地引用ID、canonical证据与派生事实验证；通用文本不支持逐断言溯源，历史保存还丢证据。 |
| B 前视偏差 | 未达到point-in-time可用标准；见E04。不将“只读最新数据”误称为已验证的回测未来函数。 |
| B 主板/创业板/科创板/北交所/ST涨跌幅 | 本次Chat主链未见按证券与生效日计算涨跌停的规则引擎；也没有证据证明它能正确回答所有例外。若回答数值，需核实最新规则，不能让模型记忆代替规则。 |
| B T+1/停牌/新股无涨跌幅期 | 执行撮合校验N/A：已查看动作仅自选、比较和研究任务，没有经纪交易执行器。规则知识问答仍属待验证，不能用N/A认定模型回答正确。 |
| B 财报披露日/报告期 | EOD源客户端请求ann_date，但投影按end_date取最新，未保留可得时点；财报问答另有disclosure_date元数据，仍需全链PIT测试。 |
| B PE/PB | EOD对pe_ttm明确标“市盈率TTM”，PB来自daily_basic字段；并非代码重新计算估值。静态/动态PE与PB具体净资产定义、负盈利口径未在本次证据中证明。 |
| B ROE/扣非/平均净资产 | EOD区分roe和roe_waa；比较适配将多个ROE别名映射到roe。未验证供应商定义与原始报表分子分母；无法判定是否扣非、是否使用平均净资产、不同定义是否真正可比。 |
| B 单季/累计 | 比较服务检查period_type/period_end/value_type等，已有年度/中报不可比测试；单季与累计不应只靠季末日期推断，真实财报样本及全字段累计转单季尚未验证。 |
| B 复权 | Agent K线默认qfq；摘要结果未完整携带复权基准。当前行情与历史复权序列的用途应分开；历史复盘需快照和基准，不能直接保证一致。 |
| B 数值来自代码 | EOD单位换算为确定性代码；Report RAG有结构化提取/代码派生事实链。通用模型仍可输出无证据数字，按高风险处理（E02/E03）。 |
| B 股票代码/简称/改名退市 | 共享resolver有主数据、别名/曾用名、后缀校验与歧义候选；旧技能重复解析绕过它，920映射错误。实际退市、改名及历史代码数据完整性未提供，无法判断。 |
| B 资金/情绪/行业周期 | 有工具/模板和新闻观察，不等于已验证资金流口径或具备可归因的买方策略。当前来源策略还会拒绝部分主题问题；完整因果分析未验证。 |
| B 买卖指令/目标价/合规 | 有关键词、提示词、文本清洗与免责声明，但E03表明并非所有出站内容都先审核；目标价换成“参考价区间”也不是事实或法律层面的合规证明。 |
| C Prompt/注入 | 系统角色和格式明确；新闻与用户内容主要在user消息，但仍是未可信输入；会话摘要升为system是实际边界缺口（E12）。 |
| C Tool失败/超时/空数据/限流 | 有逐工具wait_for、异常结果、供应商fallback及安全降级；ToolRegistry无统一deadline且状态可误报（E11），不能称所有工具都可靠重试。 |
| C 结构化解析 | FinalAnswer等有Pydantic承载；但先用中文标题正则解析Markdown，不能校验数值语义。layered契约多为dataclass；report-chat用JSON解析加引用/数值复核，各链标准不同。 |
| C 缺数据/幻觉 | 多处明确要求不知道并提供无证据fallback；这些是优点。E02证明提示约束与字符串检查不足以防幻觉。 |
| C Token/缓存/流式/并发 | 存在Redis/SWR/证据缓存、SSE和部分并行工具；答案缓存缺少历史语义键、流式token预算缺失，未测多用户负载（E07/E08/E15）。 |
| D 结构/可读性/重复 | chat_orchestrator 2551行、financial_agent 1595行（本次快照），含大量阶段兼容分支；多套证券解析、状态、审核和答案格式增加分歧。E01/E05/E11为具体后果。 |
| D 错误处理/日志 | 有错误码、异常降级、工具耗时、部分供应商错误脱敏；执行状态与审核状态仍可能虚假（E11/E13/E14）。未审计所有日志落点，不能保证日志无敏感数据。 |
| D 密钥 | 已查看配置通过环境/.env注入，LLM初始化不写死key；此结论仅限已查看代码。未做全仓历史密钥扫描，无法排除其他文件或历史提交泄漏。 |
| D 测试 | 已运行后端277、前端91个定向测试全部通过；新增审计复现仍揭示上述问题。存在财务单位/期间和数值验证测试；本次选中范围未见完整板块/ST/新股/T+1规则验收矩阵。 |
| D 依赖与可复现 | 有uv.lock/package-lock，Docker采用uv sync --frozen和npm ci，是明确优点。基础镜像和embedding模型未按不可变摘要/提交锁定；未做依赖漏洞扫描、全新构建或真实模型行为复现。 |

交易规则核对基准为本次检索到的交易所官方文本：[上交所2026交易规则](https://www.sse.com.cn/lawandrules/sselawsrules2025/trade/universal/c/c_20260424_10816492.shtml)、[深交所2026交易规则](https://docs.static.szse.cn/www/lawrules/rule/trade/current/W020260424690713155663.pdf)、[北交所交易规则](https://www.bse.cn/jygl_list/200028217.html)。**涉及具体比例、天数及例外均需核实最新规则、暂缓条文和生效日**；本报告不以记忆给出固定值。官方资料已显示存在2026年规则修订，旧知识不可直接当作当前规则。[上交所修订说明](https://www.sse.com.cn/aboutus/mediacenter/hotandd/c/c_20260424_10816474.shtml)

E05的920号段依据是[北交所证券代码编制指引公告](https://www.bse.cn/jygl_list/200021626.html)，需持续核对最新证券主数据和新旧代码映射。

对外合规的判断应结合服务内容、收费/间接获益、经营资质和对象；不能根据免责声明认定已经越过或满足证券投资咨询业务边界。此为从监管文本得到的审查要求，不是对本项目是否违法的认定；是否存在后续修订及具体适用仍需核实最新规则。[证券投资顾问业务暂行规定官方文本](https://www.sse.com.cn/lawandrules/regulations/csrcannoun/c/10117255/files/3bf4b304076849538eff00d61940125f.pdf)

## 5. 优先修复路线

以下代码是建议接口/伪实现，**尚未应用到仓库**。先修事实对象与出站门禁，再修时间和隔离；不能仅靠增加免责声明收尾。

1. **统一实体解析，删除样例默认代码（E01/E05）。** Orchestrator只解析一次，把已校验唯一实体传给每个技能和数据网关；保留market/exchange/ts_code和历史有效期，拒绝未知/矛盾后缀。回归覆盖中文简称、同名、改名、退市、新旧北交所代码、错误后缀及多股票追问。

```python
entity = context.metadata.get("primary_entity")
if not entity or context.metadata.get("ambiguity"):
    return clarification_result("请明确公司名称、代码和市场")
quote = await gateway.quote(ts_code=entity["ts_code"])
```

2. **把金融数值变成可验证事实（E02/E10）。** 事实至少绑定证券、指标定义、数值、单位、期间、披露时间、来源ID和证据版本；派生值由代码计算并记录公式与操作数。LLM只选择fact_id和生成不改变事实的说明，最终由代码渲染。所有输出字段、风险段、卡片都走同一门禁；非数字公司事实也需要证据。不可变事实包先落库，chat_messages只存引用。

```python
class Claim(BaseModel):
    fact_id: str
    entity_id: str
    metric: str
    period: str
    unit: str
    value: Decimal

def validate_claim(claim, facts):
    fact = facts[claim.fact_id]
    return all(getattr(claim, k) == fact[k]
               for k in ("entity_id", "metric", "period", "unit", "value"))
```

不要把任意全文中的相同数字、股票代码、页码或日期当作该财务指标证据。ROE还要保留扣非、净资产口径与加权/摊薄等definition_id，PE要保留TTM/静态/预测定义。

3. **所有对外正文先审核后发送（E03/E11/E13/E14）。** 模型token只进入内部草稿缓冲；UI可实时显示已发生的检索进度。审核失败或超时只输出证据摘要和缺失说明，不能标通过。工具、审核、动作、HTTP完成分别保留准确状态；审核/动作失败不得转成成功。

```python
draft = await collect_model_output(remaining_deadline())
review = validate_answer(draft, immutable_facts)
if not review.passed:
    return evidence_only_response(immutable_facts, review.errors)
await emit("final_answer", render_verified_answer(review.claims))
```

同步、SSE、layered、fallback、report-chat全部复用同一出站门禁；测试以“任何外发事件均无未审核断言”为约束，而不是只检查最后一个事件。

4. **建立研究截止时点和可得性契约（E04）。** 当前最新查询与历史时点查询显式区分；未提供PIT能力则拒绝历史决策性回答，不能静默取最新。财报按公告/真实可获得时间与版本选择，报告期只描述经营期间；市场序列保留交易日、复权方式及基准。规则问答绑定exchange/board/risk_flag/listed_trading_days/rule_effective_date与官方条款。

```python
eligible = reports.loc[reports["available_at"] <= analysis_as_of]
if eligible.empty:
    return unavailable("截至该时点无可用披露")
selected = select_latest_known_version(eligible)
```

测试边界为“报告期已经结束但公告未发布”、盘后发布、财报更正、跨年追问、停牌/复牌和不同板块规则生效日。具体交易比例和天数须由已核实规则配置提供，不写进LLM提示词当事实。

5. **修复用户隔离、缓存依赖与提交边界（E06–E09/E12/E15）。** 独立问财报接主Chat鉴权和会话owner检查；私有答案缓存按完整语义上下文隔离；公开原始证据仍可共享。结构化memory_delta与最终消息同事务提交，模型摘要作为低信任数据。叠加用户/IP/全局限流、并发及token预算。

```python
key = stable_hash({
    "tenant": user.tenant_id, "user": user.id,
    "session": session.id, "context_version": context.version,
    "security": entity.ts_code, "report_version": report.version,
    "question": question, "top_k": top_k, "prompt_version": prompt_version,
})
# 一个短事务保存final_answer、evidence_ref与memory_delta。
```

验收先用已知反例：换session绕限流、64字符键碰撞、不同历史相同追问、两轮SSE追问、跨用户共享session、缓存命中后的报告上下文一致性。通过后再做受控真实供应商与多用户并发测试。

## 6. 待核实清单

1. **使用场景仍未提供。** 个人研究可在关闭受影响路径/人工原文核对后受控使用；对外投研产品或Agent自动决策流水线尚未达到可用门槛。此判断不等同于所有页面不可用。
2. **生产运行配置未知。** 仅确认代码默认`chat_runtime_mode=legacy`、多Agent需开关；未读取或披露生产密钥，也未验证部署commit、来源治理开关、代理头重写、网关鉴权、Redis状态。
3. **真实数据覆盖未知。** Tushare权限/延迟/披露日、CNINFO存量、索引完整性、改名退市映射与复权基准，没有真实样本验收；只能确认代码调用，不能保证数据实际可取得。
4. **财务定义与抽取准确率未知。** 未核对原财报逐表及供应商完整字段字典；ROE是否扣非/平均净资产、PB净资产口径、累计转单季、跨源会计范围，以及派生操作数抽取正确性仍需专项验证。
5. **证券交易制度与监管时效。** 上述官方链接可作为复核入口，但具体数值、生效日、暂缓条文、券商权限与产品经营边界仍需核实最新规则。不对本项目是否需要持牌经营作无事实基础的法律结论。
6. **下游分析链范围。** 只检查了报告创建入口、协调器部分摘要/图结构与运行器衔接；技术/基本面/新闻/同行子分析器、完整数据供应商实现、整个RAG抽取库、全部日志/部署/认证模块未全部审计，未看到的实现无法判断。
7. **未做全量测试、生产调用、负载测试、依赖漏洞扫描、全仓历史密钥扫描或数据库迁移。** 没有真实交易、没有修改业务代码。

### 本次验证记录

- 后端第一组：186 passed（2.23s）；覆盖FinancialAgent、金融后处理、memory safety、明确代码路由、EOD数值验证和显示归一化。
- 后端第二组：91 passed（1.89s，2 warnings）；覆盖指标可比性、memory service、事务安全、LLM回答和问财报。
- 前端：4 files / 91 tests passed（1.00s）；覆盖reducer、streaming fix、事件归一化和澄清。
- 结论：**277个后端定向测试 + 91个前端定向测试通过，不等于全库测试通过。** 部分既有事务测试仅检查源码结构，不等于真实数据库端到端验收。
- [补充审计复现结果](./chatbot_review_2026-11-06_reproductions.json)：错误默认股票、数字语义错配/风险段漏检、未审核delta、未来资料获high、失败工具报success、会话键碰撞、可换session限流、system摘要指令、EOD元数据丢失均有合成输入复现。结果用于证明本地代码行为，不宣称真实模型或真实用户已发生同样事件。
- 复现最后一次运行的行情/K线/新闻/模型均替换为合成返回。探索期一次运行曾意外触发未替换的yfinance请求，因网络解析失败，随后补全替换并重新运行；最终复现结果不依赖该请求。

证据文件指纹与测试选择见范围记录。若继续修改工作区，应重新检查对应行号和结论。
