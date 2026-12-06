# HKNA Engineering Suggestion Report 13

**TradingAgents Chatbot｜第一轮复验与第二轮开发契约**

2026-11-09 · `release/demo-staging` · 工作树基线 `e457475`。开发报告列出的 9 项文件指纹全部吻合。 [第一轮开发记录](/Users/kaffy/Documents/TradingAgents/HKNA/update_report/update_196.md) · [三轮计划](/Users/kaffy/Documents/TradingAgents/HKNA/docs/suggestion/suggest12.md)

## 1. 评审范围

第一轮的本地交互止损验收通过，可以进入第二轮。复验主 Chat、HTTP/SSE、会话回读和确认动作。补测发现手动重试仍可重复执行，失败回答刷新后会丢失失败状态。两项并入第二轮的轮次恢复，保持原定三轮。

## 2. 当前架构

```text
主 Chat → 一次 SSE → 用户消息提交 → 编排 → 助手、证据和上下文提交 → 最终事件
             ↘ 未收到终态 → 显示未完成 → 会话 GET 可回读
                       ↘ 点击「重试」→ 再发 SSE，目前无轮次标识
显式 JSON → 独立保存流程 → 共用编排 → JSON 结果
动作确认／取消 → POST confirm → 明确状态；响应不明 → 会话 GET
```

当前用户请求只有正文和输出语言。两种协议分别写入，重试无法关联到已提交的同一轮次。 [请求模型](/Users/kaffy/Documents/TradingAgents/backend/app/models/chat.py:183) · [同步入口](/Users/kaffy/Documents/TradingAgents/backend/app/routers/chat.py:209) · [流式提交](/Users/kaffy/Documents/TradingAgents/backend/app/agents/chat_streaming.py:450)

## 3. 已验证的行为

| 场景 | 独立结果 |
|---|---|
| 提交后空流、只收到进度 | 本地 Chrome 的两组用例均只执行一次 SSE，零同步 POST，页面显示未完成。刷新读回已提交正文。 |
| 401、403、429、503，用户停止 | 错误状态保留，零同步补发。停止使受控服务端执行中断，未调用助手写入。 |
| 会话创建失败 | 草稿保留，重试打开后草稿仍在，未自动发送或出现模拟回复。 |
| 动作取消、失败、过期、响应丢失 | 页面与刷新后的动作状态一致。确认与取消竞争在替代锁中产生一个胜者和一个 409，浏览器通过 GET 核对。 |
| 显式同步 JSON | 现有请求格式可用，独立同步编排一次。 |

Chrome 使用新生产构建、真实 HTTP/SSE 路由及替代认证、数据库和编排。动作锁、并发提交、跨账号隔离和部署代理仍需在第二轮验证。

## 4. 进入第二轮的问题

| 编号 | 优先级 | 证据和影响 | 第二轮改法 |
|---|---|---|---|
| S13-01 | P1 | 【事实】服务端提交后丢弃 SSE 正文，点击页面「重试」，隔离 Chrome 观察到 2 次 SSE 编排，替代数据库提交 4 条消息。页面先移除本地消息，再以同正文发新请求。【推断】真实供应商调用和额度可能重复，本次未计量。 [重试入口](/Users/kaffy/Documents/TradingAgents/frontend/src/views/ChatCopilotView.vue:1053) | 将断流后的按钮定义为查询原轮次。只有用户明确选择重新生成时才分配新 ID。 |
| S13-02 | P1 | 【事实】实时 SSE 把同一条答复标为失败。会话 GET 的公开元数据省略状态，Vue 恢复助手消息时写入 `done`，刷新会把失败正文标为「已完成分析」。 [历史元数据投影](/Users/kaffy/Documents/TradingAgents/backend/app/services/chat_service.py:403) · [恢复消息](/Users/kaffy/Documents/TradingAgents/frontend/src/views/ChatCopilotView.vue:303) · [完成状态文案](/Users/kaffy/Documents/TradingAgents/frontend/src/components/chat/ChatThinkingMiniPanel.vue:248) | SSE、JSON、状态查询和会话恢复读取同一套已持久化结果状态，失败恢复为失败。 |
| S13-03 | P2 | 【事实】全量前端唯一失败断言要求行情工具进度显示「当前价 1212.1」，现实现返回「完成」。该断言与已建立的行情发布规则冲突。 [旧断言](/Users/kaffy/Documents/TradingAgents/frontend/src/tests/chatCommitReactivity.test.js:222) · [行情摘要过滤](/Users/kaffy/Documents/TradingAgents/frontend/src/utils/chatEventNormalizer.js:97) | 更新断言，检查完成状态并确认进度无行情数字。行情数值继续在已校验正文或卡片中验证。 |

S13-01 的重试分支直接开始一次新发送。 [重试代码](/Users/kaffy/Documents/TradingAgents/frontend/src/views/ChatCopilotView.vue:1057)

```javascript
const userMsg = messages.value.slice(0, idx).reverse().find(m => m.role === 'user')
if (!userMsg) return
// Remove messages from the user message onward and resend
messages.value = messages.value.slice(0, messages.value.indexOf(userMsg))
onSend(userMsg.content)
```

S13-02 的恢复路径会给助手消息固定完成状态。 [恢复代码](/Users/kaffy/Documents/TradingAgents/frontend/src/views/ChatCopilotView.vue:320)

```javascript
confirmation:    conf,
clarification:   clarificationFromMetadata(m.metadata),
..._researchFields(m.metadata),
isStreaming:     false,
status:          'done',
```

S13-03 的行情进度摘要采用通用状态。 [事件过滤](/Users/kaffy/Documents/TradingAgents/frontend/src/utils/chatEventNormalizer.js:102)

```javascript
status:  p.status === 'success' ? 'success' : 'error',
summary: (!isMarketDataTool(p.tool_name) ? p.result_summary : undefined)
  ?? (p.status === 'success' ? '完成' : '失败'),
```

## 5. 模块验收判断

| 模块 | 第一轮结论 | 第二轮验收 |
|---|---|---|
| 交互止损 | 通过本地验收 | 固化原断流用例，补手动恢复和失败刷新。 |
| 轮次服务 | 两协议仍各自写入 | 合并登记、执行占用、终态提交和公开投影。 |
| 确认动作 | 明确和不明响应的 UI 路径通过，真实库竞争待验 | 对同一确认 ID 复验确认与取消、提交后响应丢失和跨账号。 |
| 证据与会话上下文 | 现有原子写入和哈希检查可复用 | 事务失败或已软删会话零发布，重放使用原证据引用。 |
| 工具进度 | 数值过滤符合既有边界，旧测试断言失配 | 对齐旧测试和实际发布协议，复跑全量前端。 |

## 6. 第二轮契约

1. **身份与去重。** 两个发送入口接收可选 UUID `client_turn_id`。浏览器一次发送固定会话、正文和输出语言，保留恢复所需的轮次键。表 `chat_turns` 用 `(user_id, session_id, client_turn_id)` 唯一登记，另存服务端轮次 ID、规范化请求指纹、执行状态、截止时间、版本和消息引用。无键旧调用进入同一服务，由服务端生成键，保留原响应结构。历史消息继续可读。
2. **单一占用和提交。** 先验证会话归属和有效状态，原子占用与用户消息同事务写入。只有占用者启动编排及计费相关准入。执行在两个写事务之间。终态、助手消息、适用的证据和会话上下文在第二个事务内提交。复用会话版本约束和现有锁语义，真实 PostgreSQL 验证锁顺序和并发软删。已提交的确认仅产生待确认卡片，实际动作仍由独立确认接口执行。 [会话锁](/Users/kaffy/Documents/TradingAgents/backend/app/agents/chat_memory.py:70) · [助手与证据写入](/Users/kaffy/Documents/TradingAgents/backend/app/services/chat_service.py:549)
3. **查询和恢复。** 新增只读 `GET /api/v1/chat/sessions/{session_id}/turns/{client_turn_id}`，响应 `Cache-Control: no-store`。归属不符、会话已删除与不存在统一返回 `404`。已登记轮次的同键异正文或语言返回 `409`。同键同请求运行中返回状态，JSON 可用 `202`，SSE 用相同状态的事件。已完成时返回原用户和助手消息 ID、公开正文、卡片、确认和证据引用。区分轮次状态 `running / completed / failed / interrupted` 与业务结果，例如部分答复、拒绝、澄清、待确认。状态查询和会话恢复使用同一公开投影。
4. **故障语义。** 缺失终态优先查询。结果已提交即回放，运行中短轮询，状态暂不可读保留未确认。查不到登记且用户明确选择恢复发送时，只有后端协议已就绪才允许用原键请求。进程退出或截止后用版本与截止时间拦截迟到提交，同键不接管执行。提交应答不明时先查持久状态。用户点击停止只结束当前接收，持久状态以后端为准。重新生成须明确创建新键。
5. **兼容和发布。** 先迁移，再更新全部后端实例并验证协议，最后启用客户端恢复。回退时先关闭客户端恢复并保留登记表和历史记录。保留第一轮不自动重发的保护。既有正文、证据回放校验及 SSE 安全进度的约定沿用，内部诊断、草稿和未提交结果不进入公开响应。

## 7. 开发顺序和退出条件

第二轮分三个依赖步骤，作为同一轮集成验收。

| 步骤 | 交付 | 必测 |
|---|---|---|
| 2A · 后端生命周期 | 迁移、轮次服务、状态读取、两个协议适配。 | 双 worker 同键跨协议只占用和执行一次。同键异正文或语言 409，不同键同正文可分别执行。跨账号、软删、回放、旧接口兼容。 |
| 2B · 浏览器恢复 | 用同一键恢复原占位和消息，区分查询恢复与重新生成，对齐失败回放和工具进度断言。 | 提交后空流与进度后 EOF 都恢复原消息，零额外执行。失败刷新仍失败。重新生成使用新键。旧会话和显式 JSON 正常。 |
| 2C · 隔离验收 | 真实 PostgreSQL 两个应用 worker 和浏览器故障注入，留存按轮次的计数和终态。 | 断开、提交回滚、提交应答丢失、进程退出、超时迟到写入、上下文版本冲突、确认与取消竞争。已完成同键只产生一组用户／助手消息、至多一份对应证据或待确认记录。回滚零发布，竞态零死锁。全量前端、后端定向、生产构建、迁移升降级通过。 |

进入第三轮之前，S13-01、S13-02 关闭，第二轮只产生一个轮次提交实现。第三轮继续负责路由与影子调度收敛、金样本和目标环境验收。

## 8. 当前开发起点

从 **2A 的双 worker 失败用例和唯一登记**开始。先让 SSE 已提交但浏览器丢响应的用例证明现路径可重复执行，再接入共享轮次服务。并行改路由会使故障归因变难，路由收敛留在已排定的第三轮。当前使用范围仍限于人工核对的个人研究，对外放行沿用目标环境、真实模型及供应商证据条件。

## 9. 验证记录

- 独立定向复跑 **119 项前端、177 项后端通过**，后端另有 2 项环境用例跳过。开发报告的选集为 131 项前端、188 项后端，本次选集范围不同。
- 前端全量独立复跑 **860 通过、1 失败**，失败项为 S13-03。生产构建通过。新本机 Chrome 复跑原验收并验证两项恢复问题。
- 本次交付为第一轮复验和第二轮开发契约。真实 PostgreSQL 并发、代理和目标模型仍属后续验收。
