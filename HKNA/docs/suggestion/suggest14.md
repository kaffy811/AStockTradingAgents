# HKNA Engineering Suggestion Report 14

**TradingAgents Chatbot｜第二轮独立复评与第三轮收尾**

2026-11-09 · `release/demo-staging` · 工作树基线 `e457475`。第二轮开发记录列出的 33 个文件指纹全部匹配。 [第二轮开发记录](/Users/kaffy/Documents/TradingAgents/HKNA/update_report/update_197.md) · [三轮开发计划](/Users/kaffy/Documents/TradingAgents/HKNA/docs/suggestion/suggest12.md)

## 1. 评审范围

复验两个主 Chat 发送协议、真实 PostgreSQL 去重及恢复、会话回读与证据校验、Chrome 断流交互。**统一轮次的核心验收通过。** 新复现两项 P1，均属于终态与回放。第三轮先关闭这两项并冻结结果契约，再合并路由与影子调度，总计划仍为三轮。

## 2. 当前架构

```text
SSE 或 JSON → ChatTurnService.register → 会话归属、唯一键及请求指纹
            → 首事务提交轮次和用户消息 → 持有占用者执行编排
            → 最终事务提交助手、证据、上下文和轮次终态 → 对应协议发布
同键发送或轮次 GET → 读取原轮次 → 核对证据并投影结果
会话历史 GET → 读取历史消息 → 批量校验证据 → 还原页面
风险节点 → 轮次提交重新选择结果状态；会话历史按可变标记挑选快照
```

[唯一登记](/Users/kaffy/Documents/TradingAgents/backend/app/services/chat_turn_service.py:123) · [最终提交](/Users/kaffy/Documents/TradingAgents/backend/app/services/chat_turn_service.py:161) · [JSON 与 SSE 入口](/Users/kaffy/Documents/TradingAgents/backend/app/routers/chat.py:217) · [轮次查询](/Users/kaffy/Documents/TradingAgents/backend/app/routers/chat.py:202)

## 3. 已独立通过

| 范围 | 结果 |
|---|---|
| 两个独立应用进程 | PostgreSQL 17.11。SSE 已占用时，另一进程的同键 JSON 返回 202。完成后只执行一次，JSON 重放与轮次 GET 使用相同用户、助手消息 ID。杀掉占用进程并在测试库推进截止时间后，轮次收敛为中断，同键仍无法再次执行。 |
| Chrome 157.0.8103.38 | 空流及进度后断流均恢复原结果，额外编排为零。显式重新生成分配新键，普通失败回放仍显示失败。停止接收后，轮次中断且无助手结果。浏览器和双进程共用本机真实库，认证和编排为替代件。 |
| 既有真实库套件 | 78 项通过，含首事务和最终事务回滚、提交应答丢失、软删、上下文版本冲突、跨账号、动作竞态和迁移往返。另有 2 个独立探针通过其**现状复现**断言，见问题清单。 |
| 本地构建及常规测试 | 前端全量 85 文件 **865 通过**。独立后端选集 **300 通过、15 项环境用例跳过**，选集与开发报告的 368 项不同。新生产构建、迁移离线升降级通过，唯一 head 为 `v0w1x2y3z4a5`。 |

第一轮遗留的手动重试分流、普通失败刷新和行情进度断言均通过。确认动作仍通过独立接口进行。 [前端恢复](/Users/kaffy/Documents/TradingAgents/frontend/src/views/ChatCopilotView.vue:1180) · [真实库回归](/Users/kaffy/Documents/TradingAgents/backend/tests/test_chat_round2_turns.py) · [行情进度断言](/Users/kaffy/Documents/TradingAgents/frontend/src/tests/chatCommitReactivity.test.js:222)

## 4. 问题清单

| # | 严重度 | 维度 | 事实与影响 | 修复 |
|---|---|---|---|---|
| S14-01 | P1 | A/B/D | 【事实】通过真实 JSON 入口保存带不可变证据快照的现金流回答。随后在隔离库只修改助手正文为 `888.88 元` 并去掉消息元数据的 `evidence_available`，快照保留。轮次 GET、同键 JSON 重放及证据 API 均返回 503。会话历史却返回 200，并带修改后的金额。【推断】数据修复或部分损坏造成同类不一致时，刷新会话可能展示无法核验的财务正文。 [会话历史校验](/Users/kaffy/Documents/TradingAgents/backend/app/services/chat_service.py:149) · [轮次读取校验](/Users/kaffy/Documents/TradingAgents/backend/app/services/chat_turn_service.py:101) | 批量查历史中的助手快照，以标记和实际快照双向核对，并校验正文和证据哈希。复用轮次读取的规则，保持历史无证据消息兼容。 |
| S14-02 | P1 | A/C | 【事实】注入空答案及技能数据 `status=completed`，走真实编排终结器，先得到 `failed / EMPTY_FINAL_ANSWER`。最终写入时嵌套技能状态覆盖顶层状态。真实 JSON、SSE 重放、轮次 GET 和会话历史均将该结果标为 `completed`，同时保留失败码。【影响】失败被计为完成，页面和验收指标会误判。 [编排终结器](/Users/kaffy/Documents/TradingAgents/backend/app/agents/chat_orchestrator.py:1780) · [技能分支](/Users/kaffy/Documents/TradingAgents/backend/app/agents/chat_orchestrator.py:2490) · [轮次结果写入](/Users/kaffy/Documents/TradingAgents/backend/app/services/chat_turn_service.py:172) | 以编排最终顶层状态为准。仅在缺少顶层状态时使用明确的兼容默认值。分别保存轮次是否已提交和回答是否成功。 |

S14-01 的历史查询只读取标记为真的消息对应的快照。复现保留原快照，不需要修改快照触发器。 [证据选择](/Users/kaffy/Documents/TradingAgents/backend/app/services/chat_service.py:150)

```python
checked = {m.id: m.content for m in msg_rows if (m.msg_metadata or {}).get("evidence_available") is True}
if checked:
    from app.services.chat_evidence import verify_evidence_snapshot
```

S14-02 的轮次写入在看到已有兜底正文后跳过空值处理，保留了覆盖后的成功状态。 [写入前状态归并](/Users/kaffy/Documents/TradingAgents/backend/app/services/chat_turn_service.py:172)

```python
answer = str(result.answer or "").strip()
meta = dict(result.metadata or {})
skill_data = meta.get("skill_data") or {}
meta["status"] = skill_data.get("status") or meta.get("status") or "completed"
if not answer and not result.confirmation:
```

## 5. 模块验收

| 模块 | 结论 | 第三轮验证 |
|---|---|---|
| 轮次登记和事务 | 核心通过 | 继续复用共享提交及 PostgreSQL 约束。 |
| 状态和证据投影 | 两项 P1 待关闭 | 先补回归，统一业务终态和证据核对。 |
| 前端恢复与确认 | 本地通过 | 固化同键恢复零额外执行，失败或澄清等状态跨协议一致。 |
| 路由与影子运行 | 可开始冻结现状 | 按同一组样本核对优先级、证券解析、数据限制和副作用。 |
| 目标环境 | 待验 | 代理断流、完整认证、真实模型、供应商数据和性能成本。 |

## 6. 第三轮最难的边界

先区分**官方 PDF 定位**与**财报指标解释**，再合并同类官方报告影子调度。早期分支在证券上下文明确时直接定位，晚期分支会经过实体解析。两条路径均可使用同一调度实现，验收时分别核对解析时机、是否应跳过以及诊断关联。展示用计划与实际复合 Planner 仍分开，先让进度来自实际执行，再按调用方证据决定清理范围。 [早期 PDF 分支](/Users/kaffy/Documents/TradingAgents/backend/app/agents/chat_orchestrator.py:1945) · [晚期影子分支](/Users/kaffy/Documents/TradingAgents/backend/app/agents/chat_orchestrator.py:2121) · [展示计划](/Users/kaffy/Documents/TradingAgents/backend/app/agents/chat_orchestrator.py:2305) · [执行 Planner](/Users/kaffy/Documents/TradingAgents/backend/app/agents/chat_orchestrator.py:2416)

## 7. 第三轮开发与退出条件

| 顺序 | 交付 | 通过条件 |
|---|---|---|
| 3A · 固定发布契约 | 关闭 S14-01、S14-02。把两个复现改成拒绝错误发布的回归。 | 有快照无标记、有标记无快照、哈希失配均阻断相关历史正文。普通无证据历史可读。嵌套成功与最终失败冲突时，两个发送入口、状态和历史均显示失败，轮次仍可复读。 |
| 3B · 路由收敛 | 固化现有路由样本，合并官方 PDF 影子调度，并以统一的路由与原因码记录决策。 | 交易请求与历史可得性守卫、显式证券及后缀、换股指代、PDF 定位、财报指标、复合任务、受限新闻与确认动作逐项通过。默认配置零影子任务，显式实验同一合格轮次至多调度一次。财报、行情、确认和证据的可见输出与允许的差异均有记录。 |
| 3C · 工程验收与交接 | 同一候选复跑全量前端、后端定向、真实 PostgreSQL 与浏览器断流。以实际入口对比延迟、调用数和成本。 | 主 Chat 只有一个轮次提交实现和一个官方报告影子调度实现。样本零错证券、错期间、错口径或未提交发布。记录首进度和正文 P50/P95、超时、拒绝、模型调用及 token。目标环境的数据单独标明。 |

## 8. 开发起点与放行

先在第三轮的首个变更关闭两个发布问题。路由样本可并行冻结，改路由前让结果契约回归全绿。使用现有三轮计划完成工程收尾。当前仍限于人工核对的个人研究，对外放行继续以目标代理、真实登录、模型对抗、部署负载和供应商证据为准。

## 9. 复验附录

- S14-01 使用受控编排产生一个可持久化的现金流事实，通过实际 JSON 入口登记。仅对该助手行执行一次 SQL 更新，保留快照。依次调用会话历史、轮次状态、证据 API、同键 JSON。实际状态依次为 **200、503、503、503**，第一项出现 `888.88`。
- S14-02 仅替换编排分发返回值，实际 `process_message`、轮次服务、事务及协议照常运行。通过 JSON 首次提交并用 SSE 重放同键。实际得到 **`completed / EMPTY_FINAL_ANSWER`**，状态和历史均复现。
- 本次交付为独立复评与第三轮开发顺序。真实库、应用进程和浏览器均为本地隔离环境。生产负载和供应商成本未实测。
