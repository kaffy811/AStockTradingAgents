---
目前完成的工作汇总：

已完成

1. S14-01｜统一证据回放校验
   - 会话历史、轮次结果、同键重放及证据接口共用标记与快照双向核对、正文哈希和快照载荷哈希校验。历史通过同一查询读消息与快照。发现不一致时返回 503，列表预览及搜索摘要隐藏异常正文，旧的无证据消息可正常读取。
   - 真实 PostgreSQL 回归覆盖正文改写、正文改写并移除标记、仅移除标记、有标记无快照。验证异常结果未通过同键重放或会话摘要发布。 [公共校验](../../backend/app/services/chat_evidence.py) · [事务与接口回归](../../backend/tests/test_chat_round2_turns.py)

2. S14-02｜持久化编排终态
   - 元数据压缩保留编排器的顶层状态和错误码，技能状态仅用于兼容缺少顶层状态的结果。上下文提交同样优先采用顶层状态。轮次已提交与回答失败分别投影。
   - 真实 PostgreSQL 交换 SSE 和 JSON 的首次提交顺序，校验嵌套技能成功时两种协议、轮次查询和历史均显示 `failed / EMPTY_FINAL_ANSWER`，且每个同键轮次只编排一次。旧记录若仍保留该错误码，读取时按失败投影。 [状态投影](../../backend/app/services/chat_service.py) · [终态回归](../../backend/tests/test_chat_round2_turns.py)

3. 主 Chat 路由与官方报告影子调度
   - 已冻结 147 项收敛前后对照样本。实际分支统一发出路由和原因码，并记录所选路由。官方 PDF 的早期与实体解析后入口共用定位及影子交接，保留诊断关联和解析时机。默认零影子任务，显式实验同键重放只调度一次。
   - 财报指标继续进入研究技能。PDF 定位向正式报告索引传递明确年份，检查返回报告期间。多年份冲突、非年报期间、主体歧义或当前显式代码无法核对时拒绝替换成其他结果。
   - 主 Chat 移除仅用于展示的计划调用。规划进度来自实际复合 Planner，技能和工具继续使用已有执行事件。 [主编排](../../backend/app/agents/chat_orchestrator.py) · [路由回归](../../backend/tests/test_chat_round3_routing.py)

```mermaid
flowchart TD
    A["SSE / JSON"] --> B["共享轮次登记"]
    B --> C{"已登记？"}
    C -->|是| G["读取并核验证据"]
    C -->|否| D["守卫与路由"]
    D --> E["早期 / 解析后 PDF 定位"]
    D --> F["研究技能 / 实际复合计划 / 待确认动作"]
    E -.-> H["实验启用时最多一次 PDF 影子调度"]
    E --> I["同一事务保存结果与证据"]
    F --> I
    I --> J["提交后发布"]
    K["会话历史"] --> G
```

4. 本地工程验收
   - 后端定向 37 文件，741 通过、22 跳过。隔离 PostgreSQL 套件 85 通过，覆盖首事务和最终事务回滚、跨账号、提交后丢响应、证据不可变、动作竞争和迁移往返。两个选集有重叠。
   - 前端全量 85 文件、865 通过。生产构建通过，仍有既有的 Vite 分块体积告警。Alembic 离线升降级通过，唯一 head 为 `v0w1x2y3z4a5`。
   - Chrome 157.0.8103.38、两个 Uvicorn 进程及隔离 PostgreSQL 通过。空流与仅进度断流恢复原答案，额外编排为零。停止接收、显式重新生成、空答复冲突后的失败刷新及占用进程退出后的租约回读通过。认证和多数编排结果使用替代件，失败刷新经过实际编排终结器。

5. 本地固定负载对照
   - 实际 FastAPI SSE 路由与临时 PostgreSQL，使用 ASGI 进程内传输。8 个固定场景，并发 8，每侧预热后测 80 次，交替运行 3 组，下表为各组分位数的中位数。八种请求的正文、状态、原因码、确认类型与证据标记一致。财报指标口径另由定向用例验证。
   - 首进度只统计实际发送路由、规划、技能或工具事件的轮次。基线 60 次，候选 70 次，新增来自证券后缀冲突分支的诊断事件。正文计时包含待确认卡。合计无超时，40 次保护性拒绝或澄清。每组含预热的报告查询 11 次、EOD 11 次、复合执行 11 次、动作预检工具 22 次，写入证据快照 11 份。模型调用和 token 均为 0，场景使用替代数据和执行器。

| 指标 | 收敛前 P50 / P95 | 收敛后 P50 / P95 |
| --- | --- | --- |
| 首进度 | 24.80 / 40.46 ms | 22.44 / 36.70 ms |
| 正文或确认卡 | 46.88 / 54.81 ms | 45.09 / 52.38 ms |
| SSE 终态 | 47.22 / 54.99 ms | 45.63 / 52.58 ms |
| 模拟阶段及实际规划进度事件 | 90 条 / 80 请求 | 40 条 / 80 请求 |

当前工作树基线 `e457475`。本轮候选文件 SHA-256 如下。

```text
241f789eb1bf2d6df02f2dbe7ac7b609fbd3187af370a8d37f49ba6efad1d39b  backend/app/agents/chat_context_delta.py
0130fa8ad05cf6ef96540567d2a737b0380a2e4e5875677ed6b62e9051f04403  backend/app/agents/chat_orchestrator.py
32cc69dbc1dc4831a8f7652ccd76a2dc3230ca804a0fe28a8795ef9854bab113  backend/app/services/chat_evidence.py
96b7ed2aba4597773012ca9e42cc86037ed43af15613a87bddca057a7f4f0344  backend/app/services/chat_service.py
903c77238e316cacc3a795fe1dc53ee464482ff6d903676e8ac47706b2b273b8  backend/app/services/chat_turn_service.py
7234cecaceb93b06e06847004b8a61e97533593726ae811054a8f0c1c50d536f  backend/app/services/official_report_entity_hints.py
26e2551d3205a8533ab469777952a9a5e3b02d7e6fb1749cf90a5f3829cc6976  backend/tests/test_c12_session_persistence.py
7f50ec72f2562bccb3a97aa23a000150f9500e41004c769a909979c11a099f03  backend/tests/test_c13_streaming_persistence.py
8173ff430c7d129628282498ccd151bdc67ea70decfbe1d7d212dbd8585e1c86  backend/tests/test_chat_review_r2.py
06500a67b82bcb67d827a521e97f102a2d4881347195c03326d175fd35b03efe  backend/tests/test_chat_review_r5.py
f401fb1ed9711ab328d62081ea375ce44e236cf86c652619978ad9069fb082fa  backend/tests/test_chat_round2_turns.py
dfed307fe105a692366af79a7edb5cdbba9133b2d6806699675454226b492ac7  backend/tests/test_chat_round3_routing.py
f7e34e4d7122e01b721c440bc339206d996aa1171d5df09a92ab1b0c61f17196  backend/tests/test_phase7d_p0_7_theme_fail_closed.py
```

---
下一步：你需要操作

第一步：从仓库根目录运行 `zsh /private/tmp/ta_round3_backend.sh`、`bash /private/tmp/ta_round3_pg.sh` 复核本地选集。后者使用临时 PostgreSQL 17.11 和私有 Unix socket。脚本保存在本机临时目录。

第二步：在同一候选的目标环境验证真实代理断流、完整登录、模型对抗、部署负载和供应商时点证据。记录首进度及正文 P50/P95、拒绝和超时、模型调用、token 及账单成本。

第三步：按第三轮退出条件复评后再决定对外放行范围。当前仍限于人工核对的个人研究。 [第三轮开发与退出条件](../docs/suggestion/suggest14.md)
