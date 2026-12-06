# HKNA 工程评审 22 · Chatbot 行业热股与个股消息

## 1. 评审范围与结论

评审主 Chat 的两条输入「半导体行业最近有哪些热门股？」和「688146 最新消息」。覆盖意图分派、证券与行业归属、新闻时点、可信度、证据持久化和前端终态。线上只读核对了后端镜像及行业数据覆盖。实际镜像 `tradingagents-backend:prod-3f1c411bcad5-amd64` 的 7 个相关文件 SHA-256 与本地工作区一致。复现使用真实 Chat 编排、资料审查和证据生成，证券解析及数据工具使用固定样本。截图中的新闻原文和生产消息快照未经读取。

**验收结论。** 两个入口均需修复。「半导体热门股」被误判为行业新闻，且现库缺少可发布的半导体排行。「688146 最新消息」误走异动分析，跨标的资料被评为高可信，正文新闻绕过同一审查和证据快照。先收紧消息发布，再补有覆盖证明的行业排行。建议使用范围维持人工核对的个人研究。

## 2. 实际调用链

```text
半导体行业最近有哪些热门股？
  → 主 Chat → 主题正则命中「行业…有哪些」 → industry_news
  → NO_APPROVED_INDUSTRY_NEWS_SOURCE → 模板 + 缺失卡片
  → 本次未调用行业快照、新闻工具或模型

688146 最新消息
  → 主 Chat → 解析 CN/688146.SH → SkillRegistry → StockAnomalySkill
  → RAG：168 小时外部新闻 + 用户历史报告 → 文档评分 → 可信度文案
  → 行情与 K 线 → 核验财务事实 → 证据快照
  → 另取 72 小时新闻 → 直接渲染标题与日期 → 正文
  → 保存助手消息与现有数值快照 → SSE/JSON → 浏览器
```

## 3. 已验证的行为

- 行业新闻和主题研究缺少批准来源时会停止。现有治理和官方事件回归 **31 项通过**，仍应保留这些负向控制。 [治理回归](../../../backend/tests/test_phase7d_p0_7_theme_fail_closed.py)
- 异动路径先解析并校验证券，报价及区间涨跌幅使用已核验的事实。K 线缺失时显示限制，正文保留因果判断边界。消息正文和快照有哈希核验。 [数值采集](../../../backend/app/agents/chat_skills/stock_anomaly_skill.py#L56) · [证据校验](../../../backend/app/services/chat_evidence.py#L45)
- 本地复现第一问得到 `industry_news / NO_APPROVED_INDUSTRY_NEWS_SOURCE`，工具调用数 **0**。第二问用 5 条带来源时间的板块新闻、3 份其他股票报告及两项有效报价事实，得到 `stock_anomaly_skill / completed`、评分 **0.98 / high**。新闻标题出现在正文，快照只有 `price`、`change_pct`。另验证晚于查询 3 小时的新闻和缺时点新闻均可通过新闻服务的窗口函数。以上样本用于复现规则，截图的实际评分和新闻成分股名单仍待核实。

## 4. 问题与证据

| 编号 | 严重度 | 维度 | 位置与代码片段 | 事实、影响与建议 |
| --- | --- | --- | --- | --- |
| C22-01 | P0 | B/C | `NewsDataService._within_hours` 的 `return dt >= cutoff`，缺时点分支 `return True`。`StockAnomalySkill.run` 的 `news_lines.append(f"- {title}（{pub}）")`。 [窗口过滤](../../../backend/app/services/news_data_service.py#L105) · [正文出口](../../../backend/app/agents/chat_skills/stock_anomaly_skill.py#L158) | **事实**。正文另取一批新闻，未使用 RAG 审查结果。服务只限制最早时间，未来和无可验证时间记录可入选，旧缓存回退也可绕过重新筛选。**风险**。用户可能将尚不可得资料当作当前事实。截图的日期跨美东和北京时间，单凭日期无法认定本次已出现未来信息。**修复**。在共同发布出口使用冻结的 `analysis_as_of`，强制验证 `window_start ≤ published_at ≤ analysis_as_of` 及可得时间，缓存命中也走同一规则。 |
| C22-02 | P1 | A/B | `StockAnomalySkill._PATTERN` 的 `r"\|异动分析\|近期表现\|中船特气\|688146"`，`SkillRegistry.select_skill` 的 `if skill.can_handle(message, context): return skill`。 [技能匹配](../../../backend/app/agents/chat_skills/stock_anomaly_skill.py#L25) · [注册表](../../../backend/app/agents/chat_skills/registry.py#L128) | **事实**。代码和名称本身会触发异动技能。第二问被改答为异动摘要，还调用报价和 K 线。**修复**。增加确定性的 `company_news` 路由，使用完整证券解析，优先于泛化技能。异动只接收变化原因或异动意图，去掉示例标的触发。 |
| C22-03 | P1 | B/C | 新闻适配器 `_to_item` 写入 `"symbols": [symbol]`。`retrieve_context` 的 `items = [同代码] + [不同代码]`。`ConsistencyReviewAgent.review` 在两集合无交集时执行 `score -= 0.05`，总分 `avg >= 0.75` 仍可评高。 [新闻归属](../../../backend/app/data/providers/news_provider.py#L79) · [历史报告召回](../../../backend/app/agents/chat_rag/retriever.py#L121) · [一致性扣分](../../../backend/app/agents/chat_rag/review_agents.py#L153) · [评分阈值](../../../backend/app/agents/chat_rag/review_agents.py#L193) | **事实**。检索代码被当成新闻归属，其他股票报告仍被计入来源。**推断**。截图两个板块标题不能仅凭标题确认是否实际涉及中船特气。**修复**。把检索参数与原文命中分开。按市场、完整代码、发布时点和允许来源筛选后才能进入个股证据。行业背景单列，内部报告只有同标的且本轮实际引用时才计数。取消用资料均分表述结论可信度。 |
| C22-04 | P1 | A/C | `StockAnomalySkill.run` 返回 `"status": "completed"` 及 `"verified_facts": [...]`。`build_evidence_payload` 默认只取 `skill.get("verified_facts")`。 [技能结果](../../../backend/app/agents/chat_skills/stock_anomaly_skill.py#L213) · [快照字段](../../../backend/app/services/chat_evidence.py#L81) · [前端终态](../../../frontend/src/components/chat/ChatThinkingMiniPanel.vue#L252) | **事实**。有报价即可能出现「查看证据」，新闻标题、原文链接和正文引用关系未随同保存。缺 K 线或个股新闻也会进入「已完成分析」的默认展示。**修复**。把轮次执行完成和用户问题满足度分开。正文、来源计数和快照共用通过验证的资料 ID。按类别展示公告、媒体、报价或排行，旧快照只展示其原有覆盖范围。 |
| C22-05 | P1 | A/B | `_UNAPPROVED_THEME_SCOPE_RE` 含 `行业…股票/有哪些`，`_dispatch_message` 命中即 `_select_route("industry_news", …)`。`ChatQuickActions` 仍预置原问句。 [规则](../../../backend/app/agents/chat_orchestrator.py#L121) · [入口分派](../../../backend/app/agents/chat_orchestrator.py#L1926) · [快捷问题](../../../frontend/src/components/chat/ChatQuickActions.vue#L48) | **事实**。市场排序误判为新闻。只读生产查询显示，指定范围内仅有申万一级「电子」`801080` 映射，未找到半导体单独映射或快照。电子最新快照为 **2026-06-11**，记录来源 `akshare_stock_zh_a_spot`。旧分支靠全行业榜前列做名称子串匹配，并在热股工具返回时丢弃交易日、评分版本与供应商。**修复**。独立 `industry_hot_stocks`，先精确匹配分类与层级，再验新鲜度与批准来源。当前应返回「半导体分类暂未覆盖」，快捷问题按已验证能力展示。 [榜单匹配](../../../backend/app/agents/chat_skills/industry_hotspot_skill.py#L91) · [工具投影](../../../backend/app/agents/chat_tools/industry_tools.py#L139) |
| C22-06 | P2 | C/D | `retrieve_context` 用 `hours_back=168`，`StockAnomalySkill.run` 再用 `hours_back=72`。 [召回窗口](../../../backend/app/agents/chat_rag/retriever.py#L88) · [渲染窗口](../../../backend/app/agents/chat_skills/stock_anomaly_skill.py#L109) | **事实**。同一轮两次请求新闻工具，窗口不同。资料数与最终展示没有同一核对口径。**修复**。个股消息最多一次调用已批准的消息查询。仅在明确要求异动分析时并行拉取可用的行情和事件。按 `route`、耗时及拒绝原因做聚合观察。 |

## 5. 模块验收与评分

| 模块 | 当前状态 | 下一步 |
| --- | --- | --- |
| 路由及快捷入口 | 个股消息和行业热股均误分派 | 显式意图优先，快捷问题由可用能力筛选 |
| 行业快照和分数 | 有计算与持久化，现网半导体覆盖缺失 | 明确分类来源、成分版本、观察时点、来源批准、覆盖率和排序方法 |
| 新闻与可信度 | 能取候选，缺同一发布准入 | 以证券归属、来源和时点为硬条件，逐条生成可引用 ID |
| 证据和浏览器 | 行情回放机制可复用，消息证据和终态未闭环 | 扩展版本化快照契约并保留旧版回放 |

本次两条链路评分为逻辑链条 **4/10**、A 股数据正确性 **4/10**、LLM 工程 **5/10**、代码质量 **6/10**、安全合规 **5/10**。评分范围为截图涉及的能力。两条复现均可用规则和数据工具解释。真实模型对抗、当前交易规则、委托执行和供应商许可条款均为 N/A，本次不涉及这些验收。

## 6. 最难的边界

将候选资料与可发布证据分离。来源名、检索代码、文章标签和快照哈希分别描述不同属性。哈希证明保存内容一致，证券归属与时间可得性须在保存前验证。建议对新闻与官方事件引入小型结构化记录，包含 `source_id`、`source_type`、`canonical_security`、`matched_by`、`published_at`、`available_at`、`source_url` 和标题，调用方只渲染经过同一规则的记录。

## 7. 优先级与两步方案

**第一步，修个股消息和证据，关闭 P0。** 在主 Chat 为「明确股票 + 最新消息」设置窄路由，复用证券解析及现有官方披露查询。说明目前覆盖的是已收录公告。来源窗口由应用固定，输出实际窗口与截至时间。媒体只有获批准、原文链接可验证且具有个股归属证明才可进入。无证据返回 `unavailable`，部分证据返回 `partial`，轮次仍可正常保存。正文引用列表、来源数量和「查看证据」从同一组 ID 生成。旧消息快照可继续回放，旧行情快照清楚标示只覆盖行情。初次上线可复用快照 JSON 版本扩展，保持原哈希规则和授权检查。 [现有公告服务](../../../backend/app/services/official_company_event_service.py#L100) · [同事务保存](../../../backend/app/services/chat_service.py#L620)

通过字段和时区校验后，可按以下条件筛选候选。只有披露日期的记录可以进入明确标记「日期级」的公告列表。无法证明截至时点已可得时，不能进入小时级窗口。

```python
eligible = [record for record in candidates
            if record.source_approved and record.canonical_security == requested_security
            and window_start <= record.published_at <= record.available_at <= analysis_as_of]
```

**第二步，修热股路由和数据，再恢复快捷问题。** 保留真实行业新闻和主题受益问题的治理拒答。只让明确热股、排名、热度问句进入新路由。优先复用现有排名服务，补精确分类、成分版本、快照观察时点和来源契约。脚本遇到缺失或仅有时分秒时会回退服务器日期，不能据此把记录认作当日行情。使用有日期证明的供应商样本。现有 v1 算法使用行业内归一化后的 `0.7 × 成交额 + 0.3 × 涨跌幅绝对值` 两项加权，榜单须说明统计窗口及纳入范围。若当前仅有电子一级行业，应在用户确认更广范围且该范围快照合格后才返回。 [日期推断](../../../backend/scripts/refresh_industry_hot_stocks.py#L66) · [评分计算](../../../backend/app/services/hot_score_calculator.py#L83)

**P2 随第一步消化。** 合并两次新闻工具调用，记录 `route`、`reason_code`、候选数、准入数、排除原因和各阶段耗时，避免把原文或账号写入日志。

## 8. 放行条件

| 验收用例 | 必须观察到的结果 |
| --- | --- |
| `688146 最新消息`、`中船特气最近有什么消息`、`600519 最新消息` | 同走个股消息路由。缺消息时清楚区分已收录资料为空、查询失败及数据范围。报价、K 线、通用 RAG 和 LLM 调用均为零。 |
| `688146 为什么涨`、`688146 行情`、`688146 最新公告` | 分别进入异动、行情、官方披露。行情证据仍可回放。多个标的或交易所冲突按现有规则澄清。 |
| 固定查询时点，注入同公司公告、无关板块标题、其他股票报告、未来新闻、缺时点或错交易所条目 | 只有通过所有校验的记录可进入正文与快照，媒体与官方公告分栏。无关与未来记录的标题、数量及链接均不进入个股证据。 |
| `半导体行业最近有哪些热门股？`，分别注入缺分类、仅一级电子、过期、晚于查询时间及合格快照 | 缺分类要求澄清或返回覆盖缺失。过期或未来快照不标为最新。合格时从代码生成同一组排名及证据，展示交易日、观察时点、分类层级、来源及评分版本。 |
| `半导体行业最近有哪些新闻？`、`哪些半导体设备公司受益？` | 继续走来源治理。无批准来源时零新闻工具、零模型调用。 |
| SSE、JSON、刷新回读与「查看证据」 | 相同轮次显示相同业务满足度和资料 ID，新闻链接与正文一一对应。首次展开一条认证 GET。刷新读取同一快照，不重新检索或执行编排。 |

## 9. 复现与待核实

- 本地用 `process_message` 执行截图原文。第一问把工具调用设为禁止；第二问注入带当前时点的 5 条板块新闻、3 份其他股票报告、2 项合法报价事实和 K 线失败，保留真实 `retrieve_context`、`RAGReviewCoordinator`、`StockAnomalySkill` 与 `build_evidence_payload`。报告数字仅为固定样本结果。
- 核对的 7 个文件是编排器、异动技能、RAG 检索器与审查器、股票工具、新闻服务和证据构造器。生产行业查询仅对 `stock_industry_map` 和 `industry_hot_stock_snapshot` 中名称包含「半导体」或等于「电子」的 A 股记录做汇总。
- 待核实正式分类和数据源是否覆盖半导体，供应商使用范围、真实消息样本归属与时点，以及候选在目标浏览器中的回放。评审只新增本报告。
