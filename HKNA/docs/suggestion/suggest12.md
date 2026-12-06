# HKNA Engineering Suggestion Report 12

**TradingAgents Chatbot｜开发报告复评与三轮实施计划**

2026-11-09 · `release/demo-staging` · 工作树基线 `e457475`。本计划以当前工作树为准，目标是交付主 Chat 的工程简化。 [技术开发报告](/Users/kaffy/Documents/TradingAgents/HKNA/docs/suggestion/suggest11.md)

## 1. 评审范围

检查 Vue 聊天页面和 API 客户端、FastAPI 的同步和流式入口、编排及会话写入、确认动作、财报与行情边界、Compose 和冒烟脚本。复跑定向测试，并用生产构建、本机 Chrome、实际 HTTP/SSE 入口和受控替代件注入响应丢失。

认可报告的改造顺序。需要把断流场景从单一的“回退失败”拆成两种可验行为，并提前约定轮次恢复、滚动升级与退出条件。三轮内交付的范围为**生产交互止损、轮次统一、主 Chat 路由收敛**。独立问财报的生命周期、分析 API 的 LangGraph、供应商替换和模型切换由各自项目验收。

## 2. 当前架构与目标边界

```text
当前
Vue → SSE → 短事务保存用户消息 → process_message → 短事务提交助手／证据／上下文 → SSE
    ↘ 同步 POST → 请求事务保存用户消息 → process_message → 提交助手／证据／上下文 → JSON
Vue → confirm → 查会话与锁定动作 → 执行或取消 → 持久化状态

目标
Vue → SSE 或 JSON → 同一轮次服务 → 原子登记／已有结果查询
                               → 执行已有编排 → 统一终态提交 → 适配输出
                          ↘ 只读状态查询和已提交结果回放
个股页问财报 → 既有财报服务 ← 主 Chat 财报技能
```

同步入口在执行前已写入用户消息，SSE 将用户消息和最终结果分段提交。两者都没有客户端轮次 ID。编排内部现有的 `turn_id` 每次调用都会生成，当前用于上下文，无法关联网络重试。 [同步入口](/Users/kaffy/Documents/TradingAgents/backend/app/routers/chat.py:209) · [流式入口](/Users/kaffy/Documents/TradingAgents/backend/app/agents/chat_streaming.py:312) · [现有编排轮次 ID](/Users/kaffy/Documents/TradingAgents/backend/app/agents/chat_orchestrator.py:1768)

## 3. 应保留的实现

- SSE 先提交再发布，工具进度过滤正文草稿与行情数值。助手消息与证据快照共用事务，回放核验归属与哈希。统一轮次后沿用这套较严格的发布边界。 [提交顺序](/Users/kaffy/Documents/TradingAgents/backend/app/agents/chat_streaming.py:450) · [快照写入](/Users/kaffy/Documents/TradingAgents/backend/app/services/chat_service.py:549) · [证据回放](/Users/kaffy/Documents/TradingAgents/backend/app/services/chat_evidence.py:91)
- 动作确认由后端按用户和会话锁行，执行使用服务端保存的参数。浏览器根据返回状态恢复即可。 [确认入口](/Users/kaffy/Documents/TradingAgents/backend/app/routers/chat.py:377) · [确认锁](/Users/kaffy/Documents/TradingAgents/backend/app/services/chat_service.py:622)
- 路由精简沿用显式证券、历史可得性和交易所代码校验。行情保留时点、币种和数值校验，财报保留正式 PDF 版本、单元格、主体及共享额度。 [历史请求拦截](/Users/kaffy/Documents/TradingAgents/backend/app/agents/chat_orchestrator.py:1769) · [行情来源校验](/Users/kaffy/Documents/TradingAgents/backend/app/services/market_data_provenance.py) · [财报事实发布](/Users/kaffy/Documents/TradingAgents/backend/app/services/report_fact_publication.py) · [财报准入](/Users/kaffy/Documents/TradingAgents/backend/app/services/report_generation_budget.py:43)

## 4. 风险与复现

| 编号 | 优先级 | 事实、推断及影响 | 证据 |
|---|---|---|---|
| S12-01 | P0 商业流量前 | 【事实】故障注入在服务端完成 SSE 提交后丢弃全部事件。真实页面自动发同步 POST，流式和同步编排各调用一次，两条路径各调用一次用户和助手写入。【推断】真实环境可能重复消耗模型、工具和财报额度，具体供应商调用未测。 | [流式回退](/Users/kaffy/Documents/TradingAgents/frontend/src/views/ChatCopilotView.vue:685) · [零事件判定](/Users/kaffy/Documents/TradingAgents/frontend/src/views/ChatCopilotView.vue:916) |
| S12-02 | P1 | 【事实】仅转发 `agent_started` 后正常 EOF，页面结束等待，未收到正文，也未发同步请求。当前代码在 `finally` 中补 `ui_done`，且只用是否收到过事件判断流是否开始。【影响】用户无法分辨只收到进度的轮次是否完成。 | [终止状态补写](/Users/kaffy/Documents/TradingAgents/frontend/src/views/ChatCopilotView.vue:908) |
| S12-03 | P0 商业流量前 | 【事实】取消只改页面。确认包装丢弃服务端 `status`，已返回的 `expired` 或 `failed` 可被画成已执行。创建会话失败会开启模拟答复。SSE 客户端已传递 HTTP 状态，发送层仍对非 Abort 异常自动回退。【影响】页面状态与后端动作或服务状态不一致。 | [取消](/Users/kaffy/Documents/TradingAgents/frontend/src/views/ChatCopilotView.vue:1115) · [确认状态丢弃](/Users/kaffy/Documents/TradingAgents/frontend/src/views/ChatCopilotView.vue:325) · [确认展示](/Users/kaffy/Documents/TradingAgents/frontend/src/views/ChatCopilotView.vue:1033) · [演示回退](/Users/kaffy/Documents/TradingAgents/frontend/src/views/ChatCopilotView.vue:589) · [HTTP 状态](/Users/kaffy/Documents/TradingAgents/frontend/src/api/chat.js:221) |
| S12-04 | P1 | 【事实】展示计划与实际复合 Planner 分开，官方报告影子调度在两个位置出现。【推断】同一意图变更需要检查多条路径，当前未量化其额外延迟。 | [调度函数](/Users/kaffy/Documents/TradingAgents/backend/app/agents/chat_orchestrator.py:764) · [内联调度](/Users/kaffy/Documents/TradingAgents/backend/app/agents/chat_orchestrator.py:2121) · [展示计划](/Users/kaffy/Documents/TradingAgents/backend/app/agents/chat_orchestrator.py:2305) · [实际规划路径](/Users/kaffy/Documents/TradingAgents/backend/app/agents/chat_orchestrator.py:2416) |

**断流复现口径。** 浏览器拦截器先向真实 SSE 入口转发请求，等待收到 `answer_completed` 且替代数据库记录提交，再向浏览器只返回空流或首个进度帧。空流的编排计数为 SSE 1、JSON 1，写入调用合计 4 次。进度后 EOF 的编排计数为 SSE 1、JSON 0，页面允许发下一条且无最终正文。数据库、模型、检索、登录及缓存为替代件。该注入验证应用路径，真实数据库行数、代理异常重置及供应商计费进入第二轮验收。

S12-01 的零事件分支会抛出异常，随后由外层捕获并调用 `_sendApiSync`。 [零事件判定](/Users/kaffy/Documents/TradingAgents/frontend/src/views/ChatCopilotView.vue:916) · [自动同步调用](/Users/kaffy/Documents/TradingAgents/frontend/src/views/ChatCopilotView.vue:698)

```javascript
if (!anyEventReceived) {
  throw new Error('stream_not_started')
}
```

S12-02 的完成状态由前端在流结束后补写。 [终止状态补写](/Users/kaffy/Documents/TradingAgents/frontend/src/views/ChatCopilotView.vue:908)

```javascript
if (finalMsg && finalMsg.isStreaming &&
    (finalMsg.status === 'connecting' || finalMsg.status === 'streaming')) {
  applyChatUiEvent(finalMsg, { type: 'ui_done' })
  commitAssistantMessage(finalMsg)
}
```

S12-03 的取消处理先直接修改本地状态，函数其余部分只追加本地消息。 [取消处理](/Users/kaffy/Documents/TradingAgents/frontend/src/views/ChatCopilotView.vue:1115)

```javascript
function onCancel(msgId, _confirmation) {
  const origMsg = messages.value.find(m => m.id === msgId)
  if (origMsg?.confirmation) {
    origMsg.confirmation = { ...origMsg.confirmation, status: 'cancelled' }
  }
```

S12-04 的展示计划用于发进度，实际复合步骤由另一个 Planner 决定。 [展示计划](/Users/kaffy/Documents/TradingAgents/backend/app/agents/chat_orchestrator.py:2305) · [执行计划](/Users/kaffy/Documents/TradingAgents/backend/app/agents/chat_orchestrator.py:2416)

```python
if _planner.is_compound(msg):
    plan = _planner.plan(msg)
    if plan is not None and plan.steps:
        await _emit("planner_started", {"steps": len(plan.steps)})
```

## 5. 模块验收判断

| 模块 | 当前判断 | 三轮交付 |
|---|---|---|
| UI 和协议 | 可用但断流与状态展示不可靠 | 第一轮改状态，第二轮按轮次恢复。 |
| 轮次、证据和会话上下文 | 已有有效的事务边界，两协议实现分开 | 第二轮统一持久化、回放和错误转换。 |
| 动作确认 | 后端已保存状态，浏览器映射不全 | 第一轮打通取消与刷新后的状态一致。 |
| 领域服务 | 个人研究路径已验，数据覆盖依赖既有供应商 | 三轮均走原领域校验，第三轮用金样本确认。 |
| 路由与实验 | 能扩展，重复调度和展示计划增加排查成本 | 第三轮仅合并明确重复的主 Chat 分支。 |
| 部署与观测 | 有 Compose 和冒烟脚本，目标容量与成本待测 | 第二轮加入轮次级观测，第三轮固化可复跑的验收。 [部署形态](/Users/kaffy/Documents/TradingAgents/docker-compose.yml:28) · [冒烟脚本](/Users/kaffy/Documents/TradingAgents/scripts/deploy_smoke_check.sh:208) |

## 6. 核心设计决定

1. **去重键和兼容。** 浏览器在真实发送时生成 UUID 形式的 `client_turn_id`，固定会话、正文和输出语言，恢复及协议切换复用。后端先验证有效会话归属，再用 PostgreSQL 唯一约束原子登记 `(user_id, session_id, client_turn_id)`。同键异内容或语言返回 `409`。建议新增小型 `chat_turns` 表，记录状态、版本、时限、请求指纹和用户／助手消息 ID。现有消息和证据作为历史及结果来源。旧请求暂可不带键，走同一服务并取得服务端生成的键。旧请求的网络重试继续按现有协议行为处理。
2. **两次短写事务。** 占用轮次及用户消息在首个事务一并提交。耗时编排位于两个写事务之间，复用既有读取及上下文版本检查。终态更新、助手消息、证据、会话更新时间和适用的上下文更新同事务提交，再发布正文、卡片或待确认动作。SSE 只负责安全进度及序列化，JSON 返回同一已提交结果。回放用保存的 ID 和公开结果字段，并复核会话归属与证据完整性。
3. **明确恢复策略。** 完成时返回原结果，运行中返回状态与有限轮询提示，失败或中断时返回已知终态。提交响应不明确时先查记录。进程退出或租期到期时，由版本条件更新收敛为中断并隔离晚到结果，同键禁止自动接管重跑。重试导致的新轮次须由用户明确发起。这里承诺的是同键最多启动一次应用编排及一次可见提交。供应商侧的去重和内部调用重试另行验证。
4. **滚动发布。** 先迁移，再部署所有支持新协议的后端实例，验证就绪后启用客户端轮次恢复。旧后端可能忽略新增字段，混合实例期间沿用第一轮的停止自动回退策略。回滚先停用客户端恢复，保留新增表及已登记轮次。部署期间用只读查询确认归属、运行中和已完成状态。

## 7. 三轮开发计划

每轮一次集成验收。第一轮验收冻结交互语义，第二轮验收冻结轮次契约，第三轮比较重构前后行为。目标环境验收可复用同一候选并并入第三轮，所需环境或样本未到位时，单列放行状态。

| 轮次 | 开发范围 | 必须通过的验收 | 退出条件 |
|---|---|---|---|
| **1 · 交互止损** | `ChatCopilotView.vue`、`api/chat.js` 及相关前端状态测试。取消调用现有确认接口。映射 `confirmed`、`failed`、`expired`、`cancelled`，409 或响应丢失时重新读取服务端状态。会话失败保留输入和重试入口。显式演示才可生成模拟答复。暂停无轮次键的自动同步重发。 | 生产构建中创建会话失败后零模拟回复。401／403／429／服务故障保持原错误并零自动 POST。空流、只收进度、用户停止均不会被显示为成功。确认失败或过期不显示已执行。取消后刷新仍取消，确认与取消竞争仅一个状态获胜。 | 两个断流反例均不再自动重复发送或假完成。既有 JSON 调用方仍可直接使用该接口。 |
| **2 · 统一轮次** | 新增登记和结果查询，SSE／JSON 接入同一轮次服务与事务提交。给浏览器恢复接入同一 ID，按终态刷新占位消息。保留现有响应字段和事件兼容。 | 真实 PostgreSQL 上测双 worker、同键异内容、不同键相同文本、跨用户、软删、上下文版本冲突。注入登记后断开、编排中断、提交后丢事件、提交回滚、进程退出和晚到结果。完成重放返回原用户／助手 ID，同键只有一个编排开始、一个用户消息、一个最终助手消息及适用的一份证据／确认。失败终态无未提交正文及证据。验证旧客户端和旧会话可读。 | 线上启用条件可检查。出错能按轮次看到状态与阶段，安全关闭恢复后仍保留交互止损。 |
| **3 · 路由收敛与交接** | 先固定路由金样本，再合并官方 PDF 影子调度，收敛主 Chat 路由优先级与 `route`、`reason_code`。进度取自实际执行。只有调用方及有效配置已查清并有样本支撑时才移除展示计划或兼容分支。 | 金样本覆盖显式证券及后缀、指代换股、历史拦截、PDF 定位、财报指标、组合任务、受限新闻与待确认动作。逐项比较路由、工具、证券、报告期、数值和证据。两入口合同、真实库故障用例和生产构建复跑。 | 主 Chat 只有一个轮次提交入口和一个官方报告影子调度入口。关键事实样本零错配，兼容差异有记录。模型策略或闲置运行时可留待后续独立验证。 |

## 8. 第一轮开发顺序及放行门槛

1. 先固化当前两种断流复现为产品入口回归，明确只有收到可信终态事件或读到已提交结果才结束为成功。确认卡片有独立终态。生成停止和待确认动作取消使用各自状态。
2. 修复动作状态映射和取消请求，再关掉创建失败后的隐式演示。将无键自动 POST 从断流路径移除，覆盖超时、认证和限流响应。用浏览器跑完失败、恢复和刷新后交付第一轮。
3. 在第一轮验收后冻结第二轮的请求、恢复和兼容契约。第三轮使用同一候选保留模型调用数、token、缓存命中、有效答复率、超时率和首个进度及最终正文 P50／P95。按路由和数据源对比，失败与重试进入成本分子。单位成本和真实 P95 的上线门槛需先取得目标环境基线。 [指标定义](/Users/kaffy/Documents/TradingAgents/HKNA/docs/suggestion/suggest11.md:101)

**工程验收**要求定向场景中重复编排、跨用户读取、错误证券／报告期／口径发布和未提交正文发布均为零。**对外放行**仍要求目标登录链、目标代理断流和负载、真实模型对抗与供应商证据。默认 Company V2 的独立问财报入口仍为此前的单列验收项。 [独立入口与放行边界](/Users/kaffy/Documents/TradingAgents/docs/reviews/chatbot_review_2026-11-09_r10_recheck.md)

## 9. 验证记录

- 独立复跑后端 R2、R8、R9、R10、C5、C13 流式 API 与持久化，**155 通过、2 跳过**。跳过的真实 PostgreSQL 用例未纳入本次开发报告复评。输出含已有依赖和测试替身警告。
- 前端事件、答案协议、工具进度、流式和会话稳定性 **5 文件、70 项通过**。另用新生产构建跑通本机 Chrome 故障注入。未连接生产服务。
- 本次新增本评审和三轮计划。实现阶段从第一轮开始，当前工作区的业务代码、迁移和部署配置保留原状。
