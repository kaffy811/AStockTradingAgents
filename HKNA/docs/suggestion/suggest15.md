# HKNA Engineering Suggestion Report 15

**TradingAgents Chatbot｜第三轮独立复验**

2026-11-09 · `release/demo-staging` · 工作树基线 `e457475`。第三轮开发记录列出的 13 个候选文件指纹均匹配。 [第三轮开发记录](/Users/kaffy/Documents/TradingAgents/HKNA/update_report/update_198.md) · [第三轮验收计划](/Users/kaffy/Documents/TradingAgents/HKNA/docs/suggestion/suggest14.md)

## 1. 评审范围

独立复验共享轮次、两项 P1、PDF 路由、实际复合计划和浏览器恢复。**原两项 P1 已关闭，共享轮次与路由框架收敛通过本地复验。** 官方 PDF 定位还有三项 P1，涉及报告期、主体和明确报告 ID。复现均集中在现有定位器，可在第三轮内定向补验。

## 2. 当前架构

```text
SSE／JSON → 共享轮次 → 守卫与路由 → 财报技能、行情、动作或复合计划
                                   ↘ 官方 PDF 定位 → 官方报告索引
                                                     ↘ 实验启用时共用一次影子调度
→ 统一提交助手、证据和上下文 → 发布
→ 会话、轮次、证据回放共用一致性校验
风险节点 → 定位前需要一起绑定证券、报告类型、期间和报告 ID
```

早期及实体解析后分支均调用 `_locate_pdf`。实际复合 Planner 决定任务步数。 [共享 PDF 定位与调度](/Users/kaffy/Documents/TradingAgents/backend/app/agents/chat_orchestrator.py:1850) · [复合执行规划](/Users/kaffy/Documents/TradingAgents/backend/app/agents/chat_orchestrator.py:2284)

## 3. 已复验

| 项目 | 独立结果 |
|---|---|
| S14-01 证据回放 | 真实 PostgreSQL 的正文改写、正文改写并移除标记、只移除标记、有标记无快照四组通过。历史、轮次、证据与同键重放均拒绝异常结果，列表及搜索摘要未回显异常正文。 [共享校验](/Users/kaffy/Documents/TradingAgents/backend/app/services/chat_evidence.py:53) · [真实库回归](/Users/kaffy/Documents/TradingAgents/backend/tests/test_chat_round2_turns.py:236) |
| S14-02 空答复终态 | 分别从 JSON 与 SSE 首次提交，全部投影为 `failed / EMPTY_FINAL_ANSWER`，每个同键轮次只执行一次。保留错误码的旧记录可正确回放。 [真实库回归](/Users/kaffy/Documents/TradingAgents/backend/tests/test_chat_round2_turns.py:140) |
| 路由与进度 | 早期和解析后分支、默认关闭与显式实验回归通过，同键重放不会再调度。复合计划的进度步数对应实际计划。 [PDF 与规划回归](/Users/kaffy/Documents/TradingAgents/backend/tests/test_chat_round3_routing.py:31) · [真实库同键调度回归](/Users/kaffy/Documents/TradingAgents/backend/tests/test_chat_round2_turns.py:189) |
| 并发与浏览器 | 隔离 PostgreSQL 17.11、两个应用进程和 Chrome 157.0.8103.38。跨协议同键一次执行、两种断流零额外编排、显式新键、失败刷新、停止及进程退出后的中断均通过。认证及多数编排使用替代件。 |
| 套件与构建 | 后端定向 **741 通过、22 跳过**。既有隔离 PostgreSQL 套件 **85 通过**。另有 4 项探针复现下列问题。前端全量 **865 通过**，生产构建和 Alembic 离线升降级通过。 |

## 4. PDF 定位问题

以下反例从实际主 Chat JSON 入口进入，执行真实编排和官方报告索引查询。隔离库登记了贵州茅台 2023、2024 年报、2023 年三季报，以及招商银行 2023 年报。链接是测试样本，未请求供应商。

| # | 优先级 | 事实及影响 | 修复范围 |
|---|---|---|---|
| S15-01 | P1 | 【事实】问「贵州茅台2023年三季度报告PDF」和「贵州茅台2023年季报PDF」都返回 2023 年年报，状态为 `completed`。先定位 2023 年年报，再问「这份报告的PDF在哪」，返回 2024 年年报。两种行为都会把所求期间替换成其他报告。 [期间语法](/Users/kaffy/Documents/TradingAgents/backend/app/services/report_period.py:20) · [年报默认值](/Users/kaffy/Documents/TradingAgents/backend/app/agents/chat_orchestrator.py:555) · [会话主体提示](/Users/kaffy/Documents/TradingAgents/backend/app/agents/chat_orchestrator.py:498) | 识别常用季度别称，泛称「季报」时澄清，已识别非年报时明确提示不可用。指向「这份报告」时按已提交的报告 ID 和期间读取，缺少可靠绑定时澄清。仅对未限定类型、期间且未指向现有报告的请求走默认年报查询。 |
| S15-02 | P1 | 【事实】「贵州茅台和招商银行2023年年报PDF」成功返回贵州茅台单份年报。已登记的招商银行报告未返回，也未提示多标的。快速分支只识别固定名单中的贵州茅台，提前跳过完整实体解析。【推断】已知名单与其他企业混合时，可能漏掉另一标的。 [固定主体名单](/Users/kaffy/Documents/TradingAgents/backend/app/services/official_report_entity_hints.py:8) · [早期返回](/Users/kaffy/Documents/TradingAgents/backend/app/agents/chat_orchestrator.py:1972) | 保留单一、已核对主体的快路径。存在额外名称或并列意图时，走完整实体解析。当前定位器按单标的处理，多标的先澄清。 |
| S15-03 | P1 | 【事实】「贵州茅台年报PDF 报告ID 15」返回 `OFFICIAL_REPORT_NOT_FOUND`。ID 15 已登记为该证券 2023 年年报。代码先选最新一条，再比较 ID。用户指定的已登记历史原件因此无法读取。 [索引调用](/Users/kaffy/Documents/TradingAgents/backend/app/agents/chat_orchestrator.py:587) · [取一条后校验](/Users/kaffy/Documents/TradingAgents/backend/app/agents/chat_orchestrator.py:607) | 指定 ID 时先按 ID 取候选，核对证券、年度、期末日、文件类型和可得性，再发布链接。冲突或无法证明时返回明确原因。 |

S15-01 的报告期缺失时会直接套用年报默认值。 [报告类型选择](/Users/kaffy/Documents/TradingAgents/backend/app/agents/chat_orchestrator.py:563)

```python
report_type = period.report_type or "annual"
if report_type != "annual":
    return OrchestratorResult(
```

S15-02 的快路径用固定名单的命中数判定单主体。 [确定性主体提示](/Users/kaffy/Documents/TradingAgents/backend/app/services/official_report_entity_hints.py:34)

```python
names = [(name, hint) for name, hint in _OFFICIAL_REPORT_ENTITY_HINTS.items() if name in text]
codes = set(re.findall(r"(?<!\d)[0-9]{6}(?!\d)", text))
if len({hint["symbol"] for _, hint in names} | codes) != 1:
    return {}
```

S15-03 的查询条件包含证券和年份，未把报告 ID 用于选库。 [索引请求](/Users/kaffy/Documents/TradingAgents/backend/app/agents/chat_orchestrator.py:588)

```python
    report_db,
    ts_code=_ts_code_for_hint(entity_hint),
    limit=1,
    requested_year=period.year,
),
```

## 5. 模块验收

| 模块 | 本地判定 |
|---|---|
| 轮次、证据回放及空答复终态 | 通过，沿用现有实现。 |
| 主 Chat 路由和影子调度 | 路由框架通过，PDF 定位的边界回归待收尾。 |
| 个人研究环境 | 可继续人工核对。正式供应商时点证据及实际模型的验证结果单列。 |

## 6. 剩余开发边界

四组反例都可以收敛到同一个 PDF 输入绑定步骤。先构造证券、报告类型、年份／期末和报告 ID，再选择快路径或正式索引。指代只继承已提交的报告绑定，用户本轮明确指定的条件需参加冲突校验。快路径继续服务已确认的单主体。SSE、JSON、共享轮次和证据发布沿用已验收实现。

## 7. 第三轮退出条件

1. 用同一隔离库固化四组反例。两种季报措辞均不返回年报。指代追问返回已绑定报告或澄清。双标的先澄清。有效 ID 返回对应原件，ID 与证券或期间冲突时无链接。
2. 复跑已有官方 PDF 样本。明确年份命中及缺失语义保留，默认零影子调度，实验同键最多一次。含指标的财报问题继续进入研究技能。
3. 按实际个人研究能力记录真实模型和供应商样本。使用远程环境时复验实际代理、登录链和断流。部署性能使用同一配置和同一组题目验收。

## 8. 收尾建议

在第三轮内合并为一次 PDF 定位收尾。开发记录的替代数据固定样本显示，并发 8 的正文或确认卡 P95 从 **54.81 ms** 到 **52.38 ms**。该测量采用 ASGI 进程内传输与零模型调用，作为本地对照。此次独立复评未复跑负载，目标部署的响应速度和成本仍待验。当前使用范围继续限于人工核对的个人研究。 [负载设置和结果](/Users/kaffy/Documents/TradingAgents/HKNA/update_report/update_198.md:39)

## 9. 验证附录

- 四个新增探针分别覆盖季度称谓、混合名单的双主体、显式报告 ID 和报告期指代。隔离套件加探针共 89 项，额外 4 项的通过表示成功复现现状。
- Chrome 和 PostgreSQL 均使用独立临时实例。真实模型、真实登录和供应商未连接。交付为独立复评及可执行的收尾条件。
