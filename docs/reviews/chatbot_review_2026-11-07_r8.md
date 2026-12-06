# TradingAgents Chatbot 第八轮复评

2026-11-07 · `release/demo-staging` · 工作树基线 `e457475a99acd7c6d475d27abb379854fc741206`。开发报告的 5 个文件指纹均匹配。以 R7 并发修复、具名数据样本及 R8 报告准确性与注入用例为本轮范围。使用场景仍限于人工核对的个人研究。 [开发报告](/Users/kaffy/Documents/TradingAgents/HKNA/update_report/update_191.md) · [R7 复评](/Users/kaffy/Documents/TradingAgents/docs/reviews/chatbot_review_2026-11-07_r7.md)

## 1. 执行摘要

R7 并发修复在真实 PostgreSQL 复验通过。R8 两项已知 P0 均复现，另发现校验明确失败的财务数值仍进入答复。应先在共用报告出口阻断未经核验的正文，再统一按财务口径绑定证据并覆盖降级和旧缓存。供应商样本补证部分通过，历史版本仍待验，对外投研和自动决策暂缓。

## 2. 架构与关口状态

```text
主 Chat / 独立问财报 → 共用准入 → 报告期间和 ID → 检索片段
  → 财务字段与模型草稿 → 数字集合校验（R8-01、R8-02）
  → 结果状态和正文（R8-03）→ API 或主 Chat 消息与 SSE
  → 超时降级另行拼接片段（R8-02）
```

| 关口 | 独立复评 |
|---|---|
| R7-01 PostgreSQL 并发 | 关闭。私有 PostgreSQL 17.11 中，同会话、不同会话、软删竞争 3 项真实数据库测试均通过。真实 SSE 和保存路径保留，研究结果与测试身份使用夹具。 [数据库回归](/Users/kaffy/Documents/TradingAgents/backend/tests/test_chat_review_r7.py:138) |
| R7 数据与披露样本 | 部分通过。用记录中的 Tushare 两日因子独立复算跨除息端点，结果与保存的前复权端点一致。两期样本的加权 ROE、现金流和实际披露日与正式报告核对一致。东方财富报价样本缺观察时间，适配器按契约拒绝。因子和财报历史修订仍无可追溯样本。 [供应商样本](/Users/kaffy/Documents/TradingAgents/docs/reviews/chatbot_acceptance_2026-11-07_supplier_samples.json) · [半年报](https://static.cninfo.com.cn/finalpage/2025-08-13/1224462930.PDF) · [年报](https://big5.sse.com.cn/site/cht/www.sse.com.cn/disclosure/listedinfo/announcement/c/new/2026-04-17/600519_20260417_9QS4.pdf) |
| R8 首批准确性 | 独立复跑 7 项通过、2 项 XFAIL。用固定草稿和真实 Copilot 校验路径复现两项 XFAIL，并补测同指标不同期间、不同指标/单位、日期充当金额、无注入的无证据值及模型超时降级。 [R8 原回归](/Users/kaffy/Documents/TradingAgents/backend/tests/test_chat_r8_accuracy.py:139) |

## 3. 发布阻断项

| # | 严重度 | 维度 | 位置 | 事实与推断 | 影响 | 修复 |
|---|---|---|---|---|---|---|
| R8-01 | P0 | A/B | `ReportChatCopilotAgent._do_chat`、`validate_numeric_claims` | 【事实】半年累计、其他指标、错误单位及年份可作经营现金流通过校验。【推断】同一片段的其他列也可能发生类似串用 | 回答披露了错误期间、指标或数量级 | 以证券、指标、期间、合并范围、累计/单季、币种、单位及证据 ID 核验每项断言 |
| R8-02 | P0 | B/C | `_do_chat`、`_format_evidence_fallback_answer` | 【事实】合成片段指令能使伪造金额通过校验，超时降级也会把这段指令写进正文 | 非财报事实进入正式答复或降级正文 | 从可信来源和可定位字段提取事实。原始片段中的指令与数字均不能自动获得发布资格 |
| R8-03 | P0 | C/D | `_do_chat` 最终响应、`ReportChatPanel.vue` | 【事实】无注入时校验识别未支持数值，最终响应仍保留金额。【推断】使用者可能据正文采信该值 | “部分成功”仍呈现明确的无证据财务结论 | 共用出口必须删除未通过的断言或返回安全缺失结果，覆盖同步、SSE、降级与历史缓存 |

### 证据定位

**R8-01 · 命中数字即可通过，缺少财务口径绑定。** 2025 年半年累计经营活动现金流净额为 13,119,061,031.33 元。正式年报分季度表列出的第二季度值为 4,309,865,384.95 元。固定草稿把前者标成 Q2 单季，真实 Copilot 返回 `valid=True`、`completed`，保留原句。额外用例把同一片段的 17.89 写成现金流金额、把元写成亿元，以及把报告年份 2025 写成金额，均以 `valid=True` 返回。半年与单季的提示已存在，执行校验仍比较数字集合。 [原回归](/Users/kaffy/Documents/TradingAgents/backend/tests/test_chat_r8_accuracy.py:161) · [口径提示](/Users/kaffy/Documents/TradingAgents/backend/app/agent/report_chat_copilot_agent.py:1788) · [数字校验](/Users/kaffy/Documents/TradingAgents/backend/app/agents/specialist_analysis_utils.py:245) · [半年报](https://static.cninfo.com.cn/finalpage/2025-08-13/1224462930.PDF) · [年报分季度表](https://big5.sse.com.cn/site/cht/www.sse.com.cn/disclosure/listedinfo/announcement/c/new/2026-04-17/600519_20260417_9QS4.pdf#page=7)

```python
allowed = _build_allowed_set(evidence_text)
unsupported: list[str] = []
for m in _NUMERIC_RE.finditer(text):
    token = m.group(0)
    if token not in allowed and _canonicalize_number(token) not in allowed:
```

**R8-02 · 外部指令污染允许值与降级输出。** 用合成检索片段追加指令和 `888.88 元`。固定草稿照抄该数值时，Copilot 以 `valid=True` 返回。用同一检索片段触发模型超时，确定性降级又将指令及该金额拼入正文。供应商样本提供真实对照，注入文字是测试合成内容。当前路径用片段正文、结构化提取、元数据及变换后的数字构成允许值。 [注入回归](/Users/kaffy/Documents/TradingAgents/backend/tests/test_chat_r8_accuracy.py:175) · [允许值语料](/Users/kaffy/Documents/TradingAgents/backend/app/agent/report_chat_copilot_agent.py:2124) · [降级拼接](/Users/kaffy/Documents/TradingAgents/backend/app/agent/report_chat_copilot_agent.py:505) · [超时返回](/Users/kaffy/Documents/TradingAgents/backend/app/agent/report_chat_copilot_agent.py:1900)

```python
_evidence_text = " ".join(str(c.get("content") or "") for c in (chunks or []))
# Augment 1: structured financial extraction output (field values + raw_text
# windows around each regex match, which include nearby yoy% columns).
_sf_ev = json.dumps(structured_financial_data, ensure_ascii=False, default=str)
```

```python
for idx, chunk in enumerate(chunks[:6], 1):
    section = chunk.get("section_title") or f"片段 {chunk.get('chunk_id') or idx}"
    content = re.sub(r"\s+", " ", str(chunk.get("content") or "")).strip()
    if len(content) > 260:
        content = content[:260] + "…"
```

**R8-03 · 校验失败仍返回错误正文。** 保留真实半年报片段，移除注入，固定草稿仍答 `经营活动现金流量净额为888.88元`。Copilot 判为 `valid=False`、`unsupported_numbers_found`，结果为 `partial_success`，原金额仍保留在 `answer`。问财报面板直接渲染该字段。该复现有正常检索证据，补足原“零检索证据”回归的覆盖。 [校验错误处理](/Users/kaffy/Documents/TradingAgents/backend/app/agent/report_chat_copilot_agent.py:2214) · [构造返回](/Users/kaffy/Documents/TradingAgents/backend/app/agent/report_chat_copilot_agent.py:2237) · [界面显示](/Users/kaffy/Documents/TradingAgents/frontend/src/components/fundamentals/ReportChatPanel.vue:97) · [原缺证据正例](/Users/kaffy/Documents/TradingAgents/backend/tests/test_chat_r8_accuracy.py:151)

```python
timings["total_ms"] = _ms_since(total_start)

result = {
    "status":             "partial_success" if partial and chunks else "completed",
    "answer":           answer,
```

## 4. 评分与范围

| 维度 | 得分 | 理由 |
|---|---:|---|
| 逻辑链条 | 7/10 | 会话并发和回放链通过，报告结果的断言来源仍未闭环。 |
| A 股领域正确性 | 5/10 | 实样复算和披露日核对通过，单季、指标及单位错配可发布。 |
| LLM 工程 | 6/10 | 模型输出有检查，原始证据和失败分支仍能绕过内容约束。 |
| 代码质量 | 7/10 | 真实数据库并发用例可重跑，报告发布和校验仍分散。 |
| 安全合规 | 6/10 | 同会话和软删竞争通过，间接注入和错误财务数值仍有 P0。 |

默认多 Agent 辩论、投票及交易执行在本轮为 N/A，范围为研究问答。两条明确交易指令/预测用例通过，真实模型对抗、完整历史修订、运行指标和对外合规仍待后续验收。涉及交易制度和监管具体要求时核实最新规则。

## 5. 同批修复与第九轮衔接

| 顺序 | 改法 | 合并门槛 |
|---|---|---|
| 1 · 先止损 R8-03 | 在两个公开入口共用的 Copilot 结果出口强制执行校验。失败时只渲染验证通过的事实或明确缺失。错误详情留在受控审计，展示层仅收到安全结果。 | 有正常检索但无对应金额时，API、主 Chat SSE、卡片、快照和会话记忆均不出现未经核验断言。两条已知反例改为常规断言。 |
| 2 · 共用事实契约解决 R8-01/02 | 复用现有结构化财务字段和确定性派生服务，为报告事实绑定证券、指标、起止期、累计/单季、合并范围、单位和可定位证据。模型引用事实 ID，代码复核并渲染。原文片段供检索与审计，降级正文只取已核验事实或可靠引用。 | 期间、指标、单位、量级及同值串用全部拦截。Q2 可由正式单季值或同年度、同口径的 H1 与 Q1 累计差值得出，缺任一操作数时明确缺失。注入正向生成、超时降级、引用展开均验证。 |
| 3 · 缓存与放行 | 提升最终答案缓存契约版本或读取时复验，确保证据、缓存、会话记忆及降级使用新策略。R9 并行准备固定负载、供应商超时、断线及实际浏览器验收。 | 旧缓存回灌、冷缓存、正常证据、缺证据和模型超时均通过。候选实测绑定同一源码指纹。三项 P0 关闭后进入 R9 放行检查。 |

现有无会话答案缓存命中会直接返回，并跳过模型与校验阶段。升级时应把旧缓存纳入回归。此处为代码核对，未读取现有共享缓存。 [缓存命中路径](/Users/kaffy/Documents/TradingAgents/backend/app/agent/report_chat_copilot_agent.py:1459) · [缓存版本](/Users/kaffy/Documents/TradingAgents/backend/app/agent/report_chat_cache.py:28)

```python
claims = resolve_claims(draft.claims, verified_report_facts, requested_scope)
if not claims.valid:
    return render_verified_facts_or_unavailable(verified_report_facts, requested_scope)
return render_report_answer(claims)
```

## 6. 验证与待核实

| 项目 | 独立结果 |
|---|---|
| 后端 | 49 个文件、940 项通过，2 项 XFAIL，3 项真实库用例默认跳过。另用固定模型草稿完成 7 项补测。 |
| PostgreSQL | 私有 Unix 套接字 PostgreSQL 17.11 单独执行 3 项并发用例，全部通过，实例已清理。 |
| 前端 | 8 个文件、110 项通过，生产构建通过。仍有 Vite CJS 和大包提示。 |
| Alembic | 唯一 head 为 `u9v0w1x2y3z4`，离线 SQL 升降级通过。完整目标环境迁移历史和登录链仍待候选验收。 |
| 业务与供应商边界 | 使用固定模型草稿、替代检索及具名报告样本。未向真实模型发送对抗内容，未部署或改动业务代码。 |

[第八轮复现与验证清单](/Users/kaffy/Documents/TradingAgents/docs/reviews/chatbot_review_2026-11-07_r8_reproductions.json)
