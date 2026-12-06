# HKNA Engineering Suggestion Report 11

**TradingAgents Chatbot 技术开发报告｜简化编排与商业上线**

2026-11-09 · `release/demo-staging` · HEAD `e457475` 上的当前工作区

## 1. 评审范围

检查了 Vue 聊天界面与事件处理、FastAPI 入口、意图与工具编排、行情和新闻适配、财报检索与发布、PostgreSQL／Redis 状态，以及部署和冒烟脚本。以当前源码为准，包含未提交改动。以下是开发优先级与上线验收建议，线上配置、数据覆盖、并发容量和付费意愿仍需验证。

**建议保留 Vue + FastAPI + PostgreSQL + Redis 的部署形态，将主 Chat 收敛为一个处理会话轮次的服务。** 首先解决同一条消息可能重复执行、用户取消后服务端仍保留待确认动作、服务故障自动进入演示模式这三个产品问题。随后明确谁决定路由、谁写入状态、谁发布答案。行情和财报分别保留自己的事实校验，避免通用化时丢失金融语义。

## 2. 当前架构

- **入口。** 主 Chat 优先 SSE，存在同步 POST 和本地演示路径。个股页「问财报」通过独立 JSON API 接入，与主 Chat 的财报技能共用 Redis 准入和财报生成服务。 [主 Chat 页面](/Users/kaffy/Documents/TradingAgents/frontend/src/views/ChatCopilotView.vue:626) · [财报准入与生成](/Users/kaffy/Documents/TradingAgents/backend/app/services/report_generation_budget.py:110)
- **数据与分析。** 盘后研究从 Tushare 获取结构化字段并直接渲染。行情和 K 线经数据适配服务。通用问答按需使用注册工具、金融知识库和模型。财报按证券、期间和披露时点选报告，检索负责定位页面，经过版本校验的 PDF 用于提取事实。 [盘后入口](/Users/kaffy/Documents/TradingAgents/backend/app/agents/chat_orchestrator.py:1196) · [行情适配](/Users/kaffy/Documents/TradingAgents/backend/app/services/stock_data_service.py:130) · [财报发布链](/Users/kaffy/Documents/TradingAgents/backend/app/agent/report_chat_copilot_agent.py:1471)
- **状态与部署。** PostgreSQL 存储聊天、结构化会话状态与适用的证据快照。Redis 支持财报短期状态、缓存和准入。现有 Compose 已拆分前端反代、后端、迁移任务和 Redis，可在这一形态内完成本轮改造。 [聊天模型](/Users/kaffy/Documents/TradingAgents/backend/app/models/chat.py:23) · [Compose](/Users/kaffy/Documents/TradingAgents/docker-compose.yml:25)

### 目标架构

```mermaid
flowchart TB
    UI["Vue 主 Chat"] --> Transport["SSE / JSON 适配"]
    Transport --> Turn["统一轮次服务<br/>鉴权、幂等、期限、状态提交"]
    Turn --> Route{"规则路由<br/>安全与数据权限检查<br/>按需读取会话上下文"}
    Route --> Market["行情与盘后处理器"]
    Route --> Research["研究技能<br/>复合请求按有限步骤执行"]
    Route --> Action["生成待确认动作"]
    Research -->|财报分析| Report["共享财报服务<br/>准入、报告选择、事实校验"]
    ReportUI["个股页「问财报」"] -->|独立 JSON 接口| Report
    Market --> Result["类型化轮次结果<br/>状态、答案、证据、会话更新"]
    Research --> Result
    Action --> Result
    Result --> Commit["统一提交消息、证据与状态"]
    Commit -->|提交后发布最终答复| Transport
    UI -->|确认或取消| Confirm["独立动作接口<br/>服务端校验并保存状态"]
```

图中「统一轮次服务」和「类型化轮次结果」是拟议改造。共享财报服务和独立动作接口可以沿用。SSE 继续在运行中发送经过过滤的进度事件。

## 3. 应保留的设计

- **确定性快路径。** 显式证券优先于历史主题，盘后数据用代码渲染，复合 Planner 最多五步。合并路由时保留这些约束和低成本路径。 [证券优先级](/Users/kaffy/Documents/TradingAgents/backend/app/agents/chat_orchestrator.py:1868) · [Planner 步数限制](/Users/kaffy/Documents/TradingAgents/backend/app/agents/chat_planner/rule_based_planner.py:105)
- **金融证据与发布边界。** 保留来源、证券、可得时点、报告版本、合并或母公司口径、单位、数值和引用的校验。PDF 候选片段只用于定位，官方 PDF 需核验版本。SSE 过滤模型草稿，先提交再发布最终正文。回放继续检查用户归属和摘要哈希。 [PDF 版本核验](/Users/kaffy/Documents/TradingAgents/backend/app/services/verified_report_revision.py:115) · [SSE 过滤](/Users/kaffy/Documents/TradingAgents/backend/app/agents/chat_streaming.py:360) · [证据回放](/Users/kaffy/Documents/TradingAgents/backend/app/services/chat_evidence.py:91)
- **工具权限与动作确认。** 外部文本、模型结果和用户参数都可能带来注入或越权。保留已注册工具与动作分发白名单，写操作使用服务端保存的参数，先验证用户、会话与确认状态。保留主 Chat 与个股页共享的财报用户限流和全局并发准入。 [工具注册](/Users/kaffy/Documents/TradingAgents/backend/app/agents/chat_tools/registry.py:34) · [确认校验](/Users/kaffy/Documents/TradingAgents/backend/app/routers/chat.py:377) · [财报并发准入](/Users/kaffy/Documents/TradingAgents/backend/app/services/report_generation_budget.py:43)

## 4. 主要问题与简化方案

### 4.1 合并 SSE 与同步 POST 的轮次生命周期

两条路径都调用 `process_message()`，但各自负责写入、错误转换和状态更新。SSE 单独提交用户消息，生成后在短事务内保存助手消息、证据和会话更新。同步入口先写用户消息，使用同一请求会话编排后提交。客户端遇到流式异常可能发起同步 POST，请求体只有正文和语言。由此可推断，服务端已提交、但客户端未收到事件时，第二次 POST 可能再次插入消息、调用模型或消耗财报额度。该失联窗口尚未通过端到端故障注入复现。 [同步路径](/Users/kaffy/Documents/TradingAgents/backend/app/routers/chat.py:185) · [流式写入](/Users/kaffy/Documents/TradingAgents/backend/app/agents/chat_streaming.py:312) · [前端回退](/Users/kaffy/Documents/TradingAgents/frontend/src/views/ChatCopilotView.vue:685) · [请求模型](/Users/kaffy/Documents/TradingAgents/backend/app/models/chat.py:183)

**改造。** 由前端为每次真实发送生成一个 `client_turn_id`，重试与协议切换沿用同一个值。服务端以 `(user_id, session_id, client_turn_id)` 唯一登记，通过原子占用判定谁执行。同键同请求返回已有状态或结果，同键不同正文或语言返回冲突。可在现有消息表上评估独立字段及唯一索引，兼容没有该字段的历史记录。统一服务沿用短事务语义，把长耗时外部调用置于写事务之外。确认响应丢失、客户端断连和服务进程退出时，明确区分已完成、执行中、失败与状态未知，避免立即重复生成。外部供应商调用是否支持去重需要单独核实。

### 4.2 让服务端成为取消、失败和演示状态的依据

前端 `onCancel()` 只修改本地消息，后端已有 `confirmed=false` 取消路径。前端确认包装也未向调用方传递后端 `status`，成功返回 HTTP 时，动作失败或过期可能仍被渲染为已执行。另一个分支在创建会话失败时启用本地模拟回复，生产故障因此可能以演示答案呈现。 [取消交互](/Users/kaffy/Documents/TradingAgents/frontend/src/views/ChatCopilotView.vue:1115) · [确认包装](/Users/kaffy/Documents/TradingAgents/frontend/src/views/ChatCopilotView.vue:325) · [确认结果 UI](/Users/kaffy/Documents/TradingAgents/frontend/src/views/ChatCopilotView.vue:1033) · [后端取消](/Users/kaffy/Documents/TradingAgents/backend/app/routers/chat.py:424) · [演示回退](/Users/kaffy/Documents/TradingAgents/frontend/src/views/ChatCopilotView.vue:585)

**改造。** 复用现有确认接口处理取消，页面按服务端状态展示成功、失败、过期、已取消。取消失败时保留待确认状态并显示重试。保留现有行锁和状态校验，覆盖刷新后状态一致、并发确认与取消互斥的场景。演示模式改为显式入口或构建配置，商业环境关闭自动模拟回退。SSE 收到 401、403、429 或限流服务故障时按原错误处理，状态未知时按同一轮次查询或重试。 [确认行锁](/Users/kaffy/Documents/TradingAgents/backend/app/services/chat_service.py:622)

### 4.3 收敛路由决策，隔离实验模式

`_dispatch_message()` 同时处理安全、提前返回、会话指代、证券解析、诊断、动作分发和实验运行时。PDF 影子任务既可从早期分支调用调度函数，也在后面有内联调度逻辑。`CentralPlanningAgent` 生成的阶段计划在这里用于展示事件，实际复合任务由 `RuleBasedPlanner` 执行。两套计划在同一条请求上增加了修改与排查成本。 [PDF 早期路由](/Users/kaffy/Documents/TradingAgents/backend/app/agents/chat_orchestrator.py:1933) · [内联影子任务](/Users/kaffy/Documents/TradingAgents/backend/app/agents/chat_orchestrator.py:2121) · [展示计划](/Users/kaffy/Documents/TradingAgents/backend/app/agents/chat_orchestrator.py:2296) · [实际 Planner 路径](/Users/kaffy/Documents/TradingAgents/backend/app/agents/chat_orchestrator.py:2416)

**改造。** 先建立路由金样本，再把现有优先级收敛为明确的规则决策与可观察的 `route`、`reason_code`。保留显式证券直达与上下文按需加载，动作仍先确认。把影子调度合并到现有调度函数或独立实验模块，进度事件从实际执行点发出。清退某个运行时之前，核对部署配置、脚本和调用方，并比较同意图质量、耗时、成本。分析 API 的 LangGraph 独立评估。 [运行配置](/Users/kaffy/Documents/TradingAgents/backend/app/core/config.py:113) · [分析引擎入口](/Users/kaffy/Documents/TradingAgents/backend/app/routers/analysis.py:527)

### 4.4 统一结果契约，分别优化检索和模型预算

财报已共享生成入口，值得继续共用报告定位、证据回放和结果状态。主 Chat 的 `OrchestratorResult` 以字典携带多类元数据，财报事实和通用金融事实需要经过各自适配。通用金融链会消费模型流，流式异常时可能再调用一次异步生成，最终正文仍由后端校验后发布。 [编排结果](/Users/kaffy/Documents/TradingAgents/backend/app/agents/chat_orchestrator.py:214) · [证据组装](/Users/kaffy/Documents/TradingAgents/backend/app/services/chat_evidence.py:45) · [模型流与回退](/Users/kaffy/Documents/TradingAgents/backend/app/agents/financial_agent.py:1225)

**改造。** 在已有轮次结果上明确公共字段 `status`、`error_code`、`answer`、`evidence_ref` 和 `context_delta`。保留盘后、财报、通用事实的类型与校验器。对只需选择事实 ID 的场景，对照试验一次有预算的异步结构化生成，与现有 reasoner 路径比较。已验证事实足够时优先测试确定性渲染。证据不足时明确返回部分结果或不可用。以 `remaining_seconds()` 传递总期限，将调用次数、超时与降级原因按意图统计。保留两类 RAG 的数据范围，公共化检索指标和错误契约即可。 [通用事实契约](/Users/kaffy/Documents/TradingAgents/backend/app/agents/grounded_financial_answer.py:142) · [财报事实发布](/Users/kaffy/Documents/TradingAgents/backend/app/agent/report_chat_copilot_agent.py:1535) · [请求期限](/Users/kaffy/Documents/TradingAgents/backend/app/core/request_deadline.py:12)

## 5. 模块验收判断

以下状态以当前代码及本地定向测试为依据。

| 模块 | 当前判断 | 下一步验收 |
|---|---|---|
| Chat 前端与 HTTP／SSE | 核心链可用，回退与终止状态需加固 | 同一轮次跨协议最多启动一次。中途断开后显示可恢复或明确失败。生产连接失败时无模拟答复 |
| 路由、技能与 Planner | 可扩展，优先级变更牵涉多个分支 | 路由金样本覆盖显式证券、代词、PDF 定位、指标问答、组合任务、动作和受限新闻 |
| 财报与行情适配 | 已有可追溯路径，覆盖和新鲜度依赖供应商与索引 | 样本按证券、报告期、币种、单位和表格口径核对。缺数据时如实降级。按实际商用权限确认可用数据范围 |
| 会话、证据与动作 | 已有版本控制、快照和确认机制，需统一生命周期 | 在隔离 PostgreSQL 测试取消和确认竞争、重试、跨用户访问、事务回滚及快照完整性 |
| 部署、可观测性与运营 | 已有 Compose、冒烟脚本和反馈端点，未建立本报告所需的线上基线 | 用同一轮次串联请求、模型、证据和用户反馈。检查上线后的健康、延迟、故障恢复及成本 |

部署与运营依据见 [部署冒烟脚本](/Users/kaffy/Documents/TradingAgents/scripts/deploy_smoke_check.sh) · [反馈入口](/Users/kaffy/Documents/TradingAgents/backend/app/routers/mvp.py:198)。

## 6. 当前最难扩展的模块

主 Chat 编排的主要难点是**跨入口和状态的一致性**。例如新增一种财报指标，要确保两条入口选择相同证券、报告期与口径，还要验证模型超时、缓存命中和 SSE 中途断开后，正文、证据和记忆仍对应同一轮。若业务状态继续由路由、传输和技能各自修改，拆文件只能减小单文件体积。应先用轮次 ID、明确的结果契约和单一提交路径固定这些行为，再拆分路由规则与领域处理器。

## 7. 优先级与商业验收

| 优先级 | 交付 | 验收与放行条件 |
|---|---|---|
| **P0 · 商业流量前** | 修复取消、失败和演示回退。收敛 SSE／同步轮次与幂等。确认发布、证据和记忆的事务边界 | 两路并发、代理断流和提交后丢响应测试均通过。同轮次只产生一组可见消息、证据和确认记录。越权、取消后执行、错误证券或报告期发布在回归用例中零容忍 |
| **P1 · 首次放量前** | 明确路由优先级，合并影子调度，按意图建立延迟、质量、成本基线。小流量验证低成本模型路径 | 在同一批金样本和对照流量上比较。关键事实准确性、引用可核验率与有效答复率达到约定门槛，再以 p95 延迟和成本决定是否扩大 |
| **P2 · 有收益证据后** | 清退无收益的实验运行时。按付费使用反馈扩展高级报告研究 | 每个实验有负责人、期限和回退开关。按真实使用频率、付费留存与单位成本决定是否长期保留 |

商业试点可将可核验的行情与盘后摘要作为高频能力，将带页码引用的财报问答和对比研究作为付费假设。上线首轮先按意图和数据源记录以下指标，价格与配额在拿到真实使用数据后定。现有点赞和举报适合定位问题，答案准确率仍需独立人工标注样本衡量。

| 维度 | 建议口径 |
|---|---|
| 可用性 | 有效答复率、超时率、重复执行率、降级原因分布。单列证据不足与供应商不可用 |
| 准确性 | 人工标注证券、指标、报告期、数值、单位与引用页。分开统计字段准确率、引用可核验率和应答覆盖率 |
| 效率 | 分别记录首个真实进度和可用正文的 p50／p95，以及模型调用次数和缓存命中。首个进度用于体验监控，正文耗时用于性能验收 |
| 盈利 | 单次有效答复成本 = 同类请求的模型、数据和可归属基础设施成本 ÷ 有效答复数，分子纳入失败与重试。结合付费转化、留存和付费用户贡献毛利验证方案 |

生产观测以轮次 ID、路由、错误码、耗时、用量和来源类别为主。用户问题、供应商原始响应、PDF 原文和鉴权信息可能包含个人或受限数据。日志采用字段白名单，入模前评估必要字段并脱敏，限制访问与留存期限。以现有默认链为首轮对照配置，明确记录 `CHAT_RUNTIME_MODE=legacy`、`AGENT_EXECUTOR_MODE=legacy`、`ENABLE_MULTI_AGENT_ORCHESTRATOR=false` 和 `ENABLE_REPORT_CHAT_RATE_LIMIT=true`，通过部署检查核实实际生效值。 [运行模式](/Users/kaffy/Documents/TradingAgents/backend/app/core/config.py:113) · [多 Agent 开关](/Users/kaffy/Documents/TradingAgents/backend/app/core/config.py:273) · [财报限流开关](/Users/kaffy/Documents/TradingAgents/backend/app/core/config.py:298)

## 8. 建议先做的开发任务

将「**同一聊天轮次只执行一次，两个入口返回一致状态**」设为首个开发里程碑。先用小改动修复前端取消和演示回退，再把轮次唯一登记与统一提交作为独立变更。通过断流、重试和并发确认用例之后，继续精简路由与模型调用。这个顺序便于把稳定性收益与模型策略收益分开验证。

## 9. 验证记录

- **后端** · Chat R2、R8、R9、R10 和 C5 动作工具定向用例，**127 通过，2 项真实 PostgreSQL 用例未选入**。测试输出有 4 条警告，涉及依赖弃用及异步测试替身。 [财报和证据用例](/Users/kaffy/Documents/TradingAgents/backend/tests/test_chat_review_r8.py) · [PDF 版本用例](/Users/kaffy/Documents/TradingAgents/backend/tests/test_chat_review_r9.py) · [动作工具用例](/Users/kaffy/Documents/TradingAgents/backend/tests/test_c5_action_tools.py)
- **前端** · 使用项目的 Vitest 运行事件归一化、答案协议和工具进度测试，**3 个文件、32 项通过**。这些用例覆盖事件处理。重复提交、取消和演示回退属于本次代码路径发现，仍需浏览器和故障注入测试验证。 [前端事件用例](/Users/kaffy/Documents/TradingAgents/frontend/src/tests/chatEventNormalizer.test.js)
- 本次交付为开发报告，部署配置、真实供应商链路、生产负载与单位成本未实测。
