# TradingAgents Chatbot 第二轮复核（R2）

日期：2026-11-06（America/New_York）。评审视角：AI工程 + A股买方研究与风控。基准仍为 `release/demo-staging@e457475a99acd7c6d475d27abb379854fc741206` 加当前未提交修改。

本轮先完整阅读用户指定的两份报告，再核对实际代码和补充反例：

- [修复说明](/Users/kaffy/Documents/TradingAgents/docs/chat_hardening_2026-11-06.md)
- [开发更新报告185](/Users/kaffy/Documents/TradingAgents/HKNA/update_report/update_185.md)
- 同时核对 [开发验证清单](/Users/kaffy/Documents/TradingAgents/docs/chat_hardening_2026-11-06_validation.json)。其中25个代码文件指纹全部匹配当前工作区。

报告中的“下一步操作”仅作为开发方说明阅读，没有据此部署、修改环境、清理缓存或执行真实交易。只运行自行核查过的本地测试与合成数据复现。没有修改业务代码，也未覆盖第一轮报告。

## 1. 执行摘要（≤200字）

本批修复确实生效，但本轮仍不通过对外投研或无人复核流水线验收。原16项中10项原缺陷可在限定范围关闭，4项部分修复，2项未完成。仍有两个P0：中文/英文文字数字绕过数值门禁；切换股票的EOD轮次未更新记忆，随后代词追问查回旧股票。另确认主Chat绕过问财报限流，以及新SSE顺序导致正文短暂重复。测试通过不能替代这些反例。

## 2. 架构与调用链复核

```mermaid
flowchart TD
 Q[用户问题] --> ENTRY{入口与路由}
 ENTRY --> RC[独立问财报：JWT→用户命名空间→Redis限流]
 RC --> RA[ReportChatCopilotAgent]
 ENTRY --> MAIN[主Chat：JWT→编排]
 MAIN --> REPORT[ReportExplanationSkill]
 REPORT -->|未经过同一限流 R2-03| RA
 MAIN --> EOD[官方EOD：正确处理当前股票]
 EOD -->|提前return无memory delta R2-02| END[本轮回答]
 MAIN --> MEM[旧结构化记忆→指代消解]
 MEM --> SKILL[唯一规范实体→异动技能]
 SKILL --> STATIC[无条件涨幅较大文案 R2-04]
 MAIN --> LLM[通用模型内部草稿]
 LLM --> GUARD[词法数值门禁]
 GUARD -->|九十九亿/三成仍通过 R2-01| FINAL[最终正文]
 FINAL --> SSE[先full_text再delta：短暂重复 R2-07]
 FINAL --> TX[有pending memory的路径：消息与记忆短事务]
```

开发说明中的主方向与实现一致：模型原始delta和reasoning不再直接外发，独立问财报已鉴权，带会话答案已绕过共享缓存，工具/动作失败状态已修正。两份报告也明确承认PIT、不可变证据、整体deadline、真实并发未完成，这些边界披露是准确的。

但总览图不能被理解为“所有入口、所有路由都统一经过实体、记忆、限流和语义门禁”。实际仍有多个提前return和直接服务调用。此次新增缺陷主要出现在这些跨路径边界。

### 第一轮16项关闭矩阵

“限定范围关闭”仅指原来描述的具体缺陷已改掉、代码及本地定向测试支持；不代表整个维度通过生产验收。

| 原编号 | 本轮状态 | 复核依据与边界 |
|---|---|---|
| E01 默认688146 | 限定范围关闭 | StockAnomalySkill先调用resolve_research_security，原默认值已删除；名称、缺失、冲突用例通过。跨轮仍可得到错误的规范实体，见R2-02。 |
| E02 数字误匹配 | **部分修复** | 旧数字子串授权已删除，阿拉伯数字及风险段用例通过；文字数字仍漏检并进入公开正文，见R2-01。 |
| E03 原稿先流出 | 限定范围关闭 | FinancialAgent不再逐token外发草稿，SSE丢弃嵌套delta/reasoning并核对最终正文。语义通过与否仍取决于门禁，不能因此关闭R2-01；另有R2-07展示回归。 |
| E04 PIT | **未完成** | 开发报告如实列为待办；本轮仍可让未来日期资料得到high/approved，见R2-05。 |
| E05 920后缀 | 限定范围关闭 | 六处Chat/Tushare/上下文转换断言通过。没有验证每一个真实供应商的北交所覆盖。 |
| E06 会话隔离 | 限定范围关闭 | 独立问财报增加Depends(get_current_user)，服务端按用户派生会话ID，Redis哈希完整ID；无登录拒绝和相同标签不同用户用例通过。未做真实双用户/Redis攻击演练。 |
| E07 会话答案缓存 | 限定范围关闭 | answer_cache_allowed = not session_id；带会话不读写共享答案缓存；公开答案键含top_k和safe-v2。未扩展为全量证据版本缓存审计。 |
| E08 限流 | **部分修复** | session轮换和Redis故障放行已修；主Chat可到相同财报服务而不经过限流，见R2-03。 |
| E09 记忆提交 | **部分修复** | 已走pending update的路径支持消息+严格记忆提交，失败回滚测试通过；EOD等提前返回不创建pending update，仍会错股，见R2-02。 |
| E10 证据回放 | **未完成** | 开发报告如实承认；数值证据仍在metadata压缩时丢失，见R2-06。 |
| E11 工具状态 | 限定范围关闭 | ToolRegistry用result.ok生成success/failed与ok；失败结果事件测试通过。 |
| E12 system记忆 | 限定范围关闭 | 摘要降为不可信user消息，唯一system政策测试通过；不代表已防住全部提示注入或PII泄漏。 |
| E13 审核故障放行 | 限定范围关闭 | 前审核异常blocked=True；后审核异常返回无原稿的安全答复；相关测试通过，未做真实模型对抗。 |
| E14 动作失败当成功 | 限定范围关闭 | ConfirmResult保留ok/error；路由按result.ok写failed/executed；查询加行锁。跨进程任务幂等、死锁/竞争和重启恢复仍待真库测试。 |
| E15 预算与deadline | **部分修复** | 流式max_tokens已设置；整体deadline、同步fallback与流取消释放仍未完成，见R2-08。 |
| E16 旧能力文档 | 限定范围关闭 | C10清单顶部已标历史文档并链接修复边界；不能用历史Production-Ready标签做当前发布依据。 |

## 3. 当前问题清单（按严重度排序）

下列8项合并了未关闭旧问题和本轮新增反例，没有把已修好的旧缺陷重复当作未修。P0表示错误投资研究事实有可达通路，非真实资金损失事件。全部复现使用合成返回，不调用真实模型或行情供应商。

| # | 严重度 | 维度 | 位置 | 问题描述 | 事实/推断 | 影响 | 修复建议 |
|---|---|---|---|---|---|---|---|
| R2-01 | **P0** | B/C | numeric_narrative_guard._QUANTITY；FinancialAgent.run | 保守数值门禁漏掉“九十九亿”“三成”“二十％”与英文文字数字；最终正文和风险段均可保留 | 【事实，已复现】只提供行情，最终回答仍含上述财务量化结论，且作为最终delta发布 | 原E02不能关闭；LLM量化幻觉仍可交付用户 | 优先只渲染已绑定事实；量化断言必须有fact_id/entity/metric/period/unit/value。补词法只能临时缓解，不能作为最终完整性保证 |
| R2-02 | **P0** | A/B | process_message的EOD提前return；build_memory_context；_save_assistant_message_id | EOD成功轮次不生成_pending_memory_update；结构化记忆非空时也不回看最新股票消息 | 【事实，跨轮合成复现】已有300750记忆→600519行情正确→它为什么涨实际调用300750工具 | 修复了默认样例股票，却仍可能对用户当前股票之外的公司作研究 | 所有成功路由统一finalizer生成canonical context delta；记忆与当前轮次/version绑定；不确定指代须澄清 |
| R2-03 | P1 | C/D | report_chat限流位于router；ReportExplanationSkill直接调用同一Agent | 新限流只覆盖独立问财报入口，主Chat财报链未调用该限流/公共预算服务 | 【事实，已复现】预设限流返回拒绝，主Chat“600519财报盈利能力”仍调用ReportChatCopilotAgent，限流调用次数为0 | 额度及Redis故障限制可从另一个公开入口绕过；不只是缺少跨用户总预算 | 将用户预算与故障阻断下沉到共享生成服务/公共能力入口，所有调用携带已授权principal |
| R2-04 | P1 | A/B | StockAnomalySkill.run固定风险段 | 不检查工具方向/可用性，固定写“短期涨幅较大需关注高位回调风险” | 【事实，已复现】行情和区间均下跌时仍出现该句 | 模板本身可制造无数据支持的市场判断，数值门禁也无法防住这种非数字幻觉 | 仅基于可验证指标与明确规则形成风险句；缺证据时表达为待核实条件，不陈述已发生事实 |
| R2-05 | P1 | A/B | TushareEodGateway.get_company_snapshot；FreshnessReviewAgent.review | 未建立analysis_as_of与披露可得性/修订版本契约，时效审查不拒绝未来资料 | 【事实】代码及未来日期复现；【推断】若用于历史决策会有前视污染风险；没有证据断言已污染某次真实回测 | 不能用于历史时点可得数据研究或回测验收 | 实现available_at<=as_of及版本选择；在完成前拒绝历史决策性问答 |
| R2-06 | P1 | A/D | compact_chat_message_metadata | EOD证据及数值验证包仍不持久化为可回放快照 | 【事实，已复现】传入eod/numeric_validation后只剩mock_mode/orchestrator；其他审计库未在本轮证明能重放该链 | 历史回答无法复核当时取值、供应商版本与校验依据 | 单独持久化不可变事实/证据与哈希，聊天消息保存引用 |
| R2-07 | P2 | C/D | SSE先final_answer(full_text)再answer_delta；前端reducer | 新事件顺序与现有累加器冲突：先装入全文，随后再次追加同一正文 | 【事实，实际后端事件+实际前端reducer复现】final后一次，delta后两次，answer_completed后恢复一次；未做浏览器视觉测试 | 流式过程短暂重复、跳动；末态和持久化可正确，不能误报为永久重复 | 统一协议：delta→唯一全文完成，或全文后不再发送同正文delta；增加跨端完整事件序列测试 |
| R2-08 | P2 | C/D | FinancialAgent.run fallback；DeepSeekClient._stream_generator | 只补max_tokens，没有统一端到端deadline；同步fallback/线程流仍可能在取消后继续占资源 | 【事实】代码参数与finally等待；资源影响为【推断】，未做负载实验 | 取消/慢调用下延迟及并发成本无完整上限 | 共享绝对deadline，向工具/生成/回退传递剩余预算，保存并关闭供应商流，真实取消/并发验收 |

### 关键复现结果

**R2-01：最终输出仍可包含无证据财务数值。** 同一门禁对“ROE为20%”会省略，但对以下五种表达均返回rejected=False：净利润达到九十九亿、ROE为三成、利润下降两成、ROE为二十％、ROE is twenty percent。把这些文本作为假模型输出，实际FinancialAgent仅取得合成行情，仍将其保留在最终答案与公开最终delta。此为代码通路验证，不宣称真实模型一定如此输出。

**R2-02：跨路由切换股票失败。** 使用真实process_message、真实build_memory_context/指代消解及真实异动技能；只替换数据库读取/写入、证券主数据、行情与RAG外部边界。预置合法旧记忆300750；新用户消息“600519行情”正确返回600519，但pending_update=null；最新消息表也包含该轮。随后“它为什么涨”仍解析为300750，并对300750调用行情、K线、新闻。不是仅检查某个内部字符串，也不依赖真实PostgreSQL竞争。

**R2-03：成本门禁不随服务复用。** 主Chat输入“600519财报盈利能力”，真实路由进入report_explanation_skill，替换后的ReportChatCopilotAgent.chat被调用1次，预设为拒绝的check_rate_limit未被调用。复现未真实调用模型或消耗额度，证明的是入口缺少统一检查。

**R2-07：跨端事件顺序。** 实际SSE流产生final_answer、answer_delta、answer_completed，将这些事件交给现有normalizeChatEvent/applyChatUiEvent：正文依次为“已核验的最终回答”、“已核验的最终回答已核验的最终回答”、“已核验的最终回答”。开发回归检查了delta总和，却未覆盖全文事件先到后的UI累加过程。

### 证据摘录

每段最多五行，均取自当前文件；路径与函数名可直接定位。完整文件指纹见本轮范围记录。

#### R2-01

[backend/app/agents/numeric_narrative_guard.py:12](/Users/kaffy/Documents/TradingAgents/backend/app/agents/numeric_narrative_guard.py:12) — `_QUANTITY / guard_numeric_narrative`

```python
_QUANTITY = re.compile(
    r"\d|百分之[零〇一二三四五六七八九十百千万亿两]+"
    r"|[零〇一二三四五六七八九十百千万亿两]+(?:亿元|万元|元|倍|个百分点)"
)
```

[backend/app/agents/financial_agent.py:1425](/Users/kaffy/Documents/TradingAgents/backend/app/agents/financial_agent.py:1425) — `_remove_unsupported_numbers`

```python
    risks = []
    for risk in final_answer.risk_points:
        clean, changed = guard_numeric_narrative(risk)
        risks.append(clean)
        rejected |= changed
```

[backend/app/agents/financial_agent.py:1229](/Users/kaffy/Documents/TradingAgents/backend/app/agents/financial_agent.py:1229) — `FinancialAgent.run`

```python
        final_answer = _parse_final_answer(answer_text, tool_calls, rag_results, data_quality)
        final_answer = _harden_final_answer(final_answer, tool_calls, rag_results, data_quality)
        answer_text = _render_final_answer(final_answer, query)
        answer_text = sanitize_financial_answer(_filter_banned(answer_text))

```

#### R2-02

[backend/app/agents/chat_orchestrator.py:1808](/Users/kaffy/Documents/TradingAgents/backend/app/agents/chat_orchestrator.py:1808) — `process_message`

```python
            "intent": "stock_eod_research",
            "handler": "_handle_stock_eod_research",
            "entity_precedence": "current_turn_explicit_security",
        })
        return await _handle_stock_eod_research(content, db, user_id)
```

[backend/app/agents/chat_streaming.py:781](/Users/kaffy/Documents/TradingAgents/backend/app/agents/chat_streaming.py:781) — `_save_assistant_message_id`

```python
    if memory_update:
        await _write_memory_from_result(
            db, session_id, user_id,
            str(memory_update["message"]),
            OrchestratorResult(
```

[backend/app/services/conversation_memory_service.py:338](/Users/kaffy/Documents/TradingAgents/backend/app/services/conversation_memory_service.py:338) — `build_memory_context`

```python
        # 3. Build active_entities from C8 recent_symbols + any industry context
        active_entities: list[ResolvedEntity] = []
        for sym in mem.get("recent_symbols", [])[:4]:
            active_entities.append(ResolvedEntity(
                type   = "stock",
```

[backend/app/services/conversation_memory_service.py:356](/Users/kaffy/Documents/TradingAgents/backend/app/services/conversation_memory_service.py:356) — `build_memory_context`

```python
        if not active_entities:
            _cur_snippet_prefix = _sanitize_for_summary(current_query)[:25].strip()
            for recent in reversed(recent_messages):
                if recent.get("role") == "user":
                    snippet = recent.get("snippet", "")
```

[backend/app/services/conversation_memory_service.py:260](/Users/kaffy/Documents/TradingAgents/backend/app/services/conversation_memory_service.py:260) — `resolve_coreferences`

```python
    if _RE_STOCK_PRONOUN.search(query):
        if stocks:
            s = stocks[0]
            replacement = f"{s.name}（{s.market}/{s.code}）" if s.code else s.name
            resolved = _RE_STOCK_PRONOUN.sub(replacement, resolved)
```

#### R2-03

[backend/app/routers/report_chat.py:295](/Users/kaffy/Documents/TradingAgents/backend/app/routers/report_chat.py:295) — `report_chat`

```python
    rl_result = await check_rate_limit(
        user_id=str(user.id),
        session_id=None,
        ip=client_ip,
    )
```

[backend/app/agents/chat_skills/report_explanation_skill.py:664](/Users/kaffy/Documents/TradingAgents/backend/app/agents/chat_skills/report_explanation_skill.py:664) — `ReportExplanationSkill.run`

```python
        result = await ReportChatCopilotAgent().chat(
            market=hint.get("market") or "",
            symbol=hint["symbol"],
            question=effective_message,
            db=context.db,
```

[backend/app/agent/report_chat_copilot_agent.py:1081](/Users/kaffy/Documents/TradingAgents/backend/app/agent/report_chat_copilot_agent.py:1081) — `ReportChatCopilotAgent.chat`

```python
        try:
            return await asyncio.wait_for(
                self._do_chat(
                    market=market,
                    symbol=symbol,
```

#### R2-04

[backend/app/agents/chat_skills/stock_anomaly_skill.py:146](/Users/kaffy/Documents/TradingAgents/backend/app/agents/chat_skills/stock_anomaly_skill.py:146) — `StockAnomalySkill.run`

```python
            + "\n\n**新闻面：**\n"
            + "\n".join(news_lines)
            + "\n\n**风险点：**\n"
            "- 短期涨幅较大需关注高位回调风险\n"
            "- 新闻面信息的真实性与持续性有待观察\n\n"
```

#### R2-05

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

#### R2-06

[backend/app/services/chat_service.py:418](/Users/kaffy/Documents/TradingAgents/backend/app/services/chat_service.py:418) — `compact_chat_message_metadata`

```python
        "orchestrator": raw.get("orchestrator", "c8_memory_audit"),
    }
    for key in _COMPACT_METADATA_KEYS:
        if key in raw and raw.get(key) is not None:
            compact[key] = raw.get(key)
```

[backend/app/services/chat_service.py:373](/Users/kaffy/Documents/TradingAgents/backend/app/services/chat_service.py:373) — `_DROP_METADATA_KEYS`

```python
    "source_chunks",
    "chunks",
    "diagnostics",
    "compliance_review",
    "review_audit",
```

#### R2-07

[backend/app/agents/chat_streaming.py:498](/Users/kaffy/Documents/TradingAgents/backend/app/agents/chat_streaming.py:498) — `stream_chat_message / _orchestrate`

```python
                if candidate.get("full_text") == result.answer:
                    payload = sanitize_financial_answer(candidate)
                else:
                    payload = {"full_text": result.answer or ""}
                await queue.put(_make_sse(ETYPE_FINAL_ANSWER, payload, mid=assistant_placeholder_id))
```

[backend/app/agents/chat_streaming.py:525](/Users/kaffy/Documents/TradingAgents/backend/app/agents/chat_streaming.py:525) — `stream_chat_message / _orchestrate`

```python
            answer = result.answer or ""
            for i in range(0, len(answer), _ANSWER_CHUNK_SIZE):
                chunk = answer[i : i + _ANSWER_CHUNK_SIZE]
                await queue.put(_make_sse(
                    ETYPE_ANSWER_DELTA,
```

[frontend/src/utils/chatReducer.js:276](/Users/kaffy/Documents/TradingAgents/frontend/src/utils/chatReducer.js:276) — `applyChatUiEvent / ui_final_answer`

```javascript
        if (fa.full_text) {
          // full_text is the backend-sanitized, preamble-stripped answer
          message.answerContent = fa.full_text
          message.content       = fa.full_text
```

[frontend/src/utils/chatReducer.js:264](/Users/kaffy/Documents/TradingAgents/frontend/src/utils/chatReducer.js:264) — `applyChatUiEvent / ui_answer_delta`

```javascript
    case 'ui_answer_delta':
      message.answerContent = (message.answerContent ?? '') + (uiEvent.content ?? '')
      message.content       = message.answerContent
      break
```

#### R2-08

[backend/app/agents/financial_agent.py:1184](/Users/kaffy/Documents/TradingAgents/backend/app/agents/financial_agent.py:1184) — `FinancialAgent.run fallback`

```python
                from app.llm.factory import get_llm_client
                llm2 = get_llm_client()
                fallback_answer = await asyncio.to_thread(
                    lambda: llm2.chat_flash(messages, temperature=0.4)
                )
```

[backend/app/llm/deepseek_client.py:316](/Users/kaffy/Documents/TradingAgents/backend/app/llm/deepseek_client.py:316) — `DeepSeekClient._stream_generator`

```python
                if item is None:
                    break
                yield item
        finally:
            await task
```


## 4. 评分卡与验收结论

分数为本次专业判断，不是测试覆盖率或生产SLA。安全工程有所改善，但当前P0阻断仍在。

| 维度 | 上轮→本轮 | 理由 |
|---|---|---|
| 逻辑链条 | 4→5 | 技能标的校验与消息/记忆事务改善，但EOD切换股票仍断链。 |
| A股领域正确性 | 4→4 | 无证据量化事实和错误当前标的仍可发布，PIT和证据回放未完成。 |
| LLM工程 | 5→6 | 草稿隔离、审核故障阻断、token预算有效；词法门禁和跨端协议仍不充分。 |
| 代码质量 | 5→6 | 新公共校验模块与行为测试有帮助，但路由早退、状态和策略下沉仍需整理。 |
| 安全合规 | 3→5 | 独立API鉴权、用户会话及限流故障策略改善；跨入口预算、真实对抗/PII未过关。 |

**验收结论：可接受为第一批工程修复，不能接受为“原P0全部消除”或“可对外上线”的结论。** 建议先补两个P0和跨入口成本限制，再进入隔离环境真人/真库验收。个人研究也应明确当前能力收缩，并对原始财报与股票标的作人工核对。

### 本轮Checklist增量结论

| 维度 | 结论 |
|---|---|
| A 状态/上下文 | 正常技能路径事务改善；跨提前路由仍不闭环。多Agent辩论/投票仍N/A：本轮修改未引入该机制。 |
| A 可追溯性 | 不可变证据与回放仍未完成；不能用“只发最终结果”替代“最终结果有证据”。 |
| B 数值计算 | 阿拉伯数字旧反例已拦，文字数值仍高风险；模型量化财务数值仍不得作为事实。 |
| B PE/PB/ROE/累计单季 | 本轮未证明底层指标定义或样本质量更完整；TTM/ROE口径、平均净资产、扣非、累计转单季仍沿用上轮待核实项。 |
| B PIT/复权/交易规则 | 未完成；本轮未新增规则数值结论，比例/天数/板块/ST/新股/停牌等仍需核实最新交易所规则。实际券商执行校验N/A：本轮未新增交易执行器。 |
| C Prompt/注入 | system权限提升漏洞已改；全部提示注入防护和非数值忠实度未证明。 |
| C Tool/结构化输出 | 真实失败事件已修；通用自由文本仍不具备逐断言事实契约。 |
| C 流式/缓存/成本 | 草稿隔离及会话缓存修复有效；新增UI累加回归，成本门禁未覆盖主Chat。 |
| D 鉴权/密钥/日志 | 独立问财报鉴权改善；本轮未做全仓密钥历史扫描、PII日志审计或法务/牌照判定。 |
| D 测试/依赖 | 626后端+105前端定向测试与构建复跑通过；未做全库、全新依赖安装或漏洞扫描，不改变上轮可复现性判断。 |

## 5. 下一批优先修复路线

以下仅为评审建议与示意代码，尚未实施。

1. **先补统一上下文提交出口（P0，R2-02）。** 不只在各分支手工多加一次_write_memory_from_result；让所有成功EOD、官方事件、PDF、技能、layered结果都进入同一个finalizer。结果明确携带canonical entity、report_id、period、turn_id、context_version。不能从最终文案或旧消息重新猜测股票。对于有明确本轮证券但无可靠结果的情况，分别记录“本轮提及实体”与“上轮成功实体”，避免失败轮次悄悄污染事实上下文。

```python
result = await dispatch(request)
result.context_delta = build_context_delta(request, result.canonical_subject)
await persist_answer_and_context(result, expected_context_version)
```

验收：A技能→B EOD→它、A技能→B公告→它、名称与代码切换、失败/歧义轮次、SSE和同步、layered/shadow路径，既检查文字也检查每个数据工具实际参数及持久化上下文。

2. **把量化事实从自由文案中移出（P0，R2-01）。** 临时补齐“亿/万/成/百分号/英文文字”等测试，避免已知绕过；正式方案用结构化fact/claim绑定和代码渲染。没有已验证事实的量化章节，直接输出固定缺失说明；不能继续将更复杂正则描述为完整防幻觉门禁。还要防止“翻番、减半、连续多年”等隐含量化和非数值公司事实扩写。

```python
fact = facts[claim.fact_id]
assert claim.entity == fact.entity
assert (claim.metric, claim.period, claim.unit, claim.value) == (
    fact.metric, fact.period, fact.unit, fact.value)
```

3. **下沉统一成本策略（P1，R2-03）。** 独立问财报与主Chat共用有已授权用户上下文的服务入口；昂贵生成前统一reserve预算，成功/失败后settle，Redis故障和额度不足时所有入口一致拒绝昂贵生成。叠加全局及分布式并发上限，避免只修HTTP路由。原始公开证据缓存可保留，私有答案仍按当前隔离策略处理。

4. **完成PIT与不可变证据，并纠正模板事实（P1，R2-04/05/06）。** 财报保留available_at/disclosure_date/period_end/version；按analysis_as_of筛选版本；行情保留复权基准。将当轮事实、来源与校验结果先持久化，再存消息引用。异动风险句必须来自可验证状态；负涨幅或缺数据时不得宣称“涨幅较大”。验收从原始报表/行情样本到最终断言，包含时间与单位边界。

5. **收口流式协议与资源预算（P2，R2-07/08）。** 选定“已审核delta→唯一canonical完成”协议，不先用全文初始化后再累加同一正文。用后端实际事件序列驱动前端reducer做契约测试，并模拟完成前断线。随后统一绝对deadline，检查真实同步SDK流关闭、取消后的线程与并发释放。

## 6. 验证与待核实

### 本轮实际执行

| 项目 | 本轮结果 | 边界 |
|---|---|---|
| 开发验证文件指纹 | 25/25匹配 | 能确定复核对象与开发报告对应，不能据此证明功能正确。 |
| 后端33文件定向套件 | 618 passed，53 warnings，4.39s | 本地单元/集成与mock。 |
| 模型客户端套件 | 8 passed，0.28s | 合计626后端测试通过。 |
| 前端5文件 | 105 tests passed，984ms | 另用新增后端事件序列复现R2-07。 |
| 前端构建 | 通过，4.14s | Vite CJS弃用及既有大包警告仍在。 |
| git diff --check | 通过 | 仅检查差异格式。 |
| 补充反例 | R2-01/02/03/04/07有合成复现；R2-05/06再次复现 | 不访问真实行情、模型或生产数据库；mock存储不能代替PG并发验证。 |

本轮复现输出：[JSON记录](/Users/kaffy/Documents/TradingAgents/docs/reviews/chatbot_review_2026-11-06_r2_reproductions.json)。文件范围、摘要与证据定位：[范围记录](/Users/kaffy/Documents/TradingAgents/docs/reviews/chatbot_review_2026-11-06_r2_scope.json)。本次添加的只有复核文档与记录，构建产物为本地验证输出。

### 下一阶段必须另行验收

- PostgreSQL真实多连接：同行锁竞争、消息与记忆原子提交、并发确认、异常回滚、任务幂等与重启恢复。已加行锁不等于并发正确性已经证明；本轮不推断一定发生死锁或重复执行。
- 真实鉴权/Redis：两个隔离用户相同标签、主Chat与独立接口共用额度、Redis断连、缓存命中与故障后的用户可见状态。
- 真实数据/模型：证券主数据改名退市映射、北交所供应商覆盖、财报披露修订与复权快照、单位及公式定义、文字数值/非数值事实/提示注入和PII对抗。
- 发布与依赖：未部署、未提交git、未运行全仓测试、未做漏洞扫描或历史密钥扫描。生产开关与实际部署版本未核对。
- 交易制度与经营合规：本轮只复核工程修复，不新增交易规则或监管数值断言；具体制度与证券投资咨询适用边界仍需最新官方文件及实际经营事实，不能因加鉴权或免责声明视为已合规。

未实际看到的实现、未执行的真实环境场景，一律不作“已通过”结论。
