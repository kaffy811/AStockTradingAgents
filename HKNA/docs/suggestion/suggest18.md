# TradingAgents 技术开发描述报告 18

**生产重新部署的三项 P0 修复**

适用基线为 `release/demo-staging@e457475` 的已评审工作区。本文中的新接口、配置和表为开发契约。复现、证据定位和现状测试结果见前两份评审。 [生产评审](/Users/kaffy/Documents/TradingAgents/HKNA/docs/suggestion/suggest16.md) · [独立复评](/Users/kaffy/Documents/TradingAgents/HKNA/docs/suggestion/suggest17.md)

## 1. 目标与交付范围

| 编号 | 已复现现象 | 工程交付 |
|---|---|---|
| P0-1 | 普通账号 12 批请求触发 384 次模拟模型调用，并写入 384 条缓存 | 翻译总开关、可信内容准入、跨 worker 账号及全局预算、受控重试 |
| P0-2 | 反向财务译文通过校验，被缓存并可供页面及导出读取 | 结构化事实渲染、原文回退、译文缓存换代、统一页面与导出契约 |
| P0-3 | 迁移退出 42 后仍启动候选，`200 / degraded` 可被判为通过 | 迁移前保留旧服务、候选严格就绪、认证冒烟、受控切流和保留数据的回滚 |

设两个可验交付。**A 交付**关闭付费动态翻译，保留静态英文及明确标记的原文，完成部署门禁，供人工核对的个人研究候选使用。**B 交付**补齐预算和可信译文发布，经过独立验收后才允许启用动态英文。A 的放行结果只覆盖关闭动态翻译的配置。

```text
Vue 页面／导出 → 静态词典、事实模板或原文
译文 API／新闻预热 → 同一策略入口 → 内容分类 → 当前版本缓存
                             → 获得任务占用 → 预留账号和全局额度
                             → 有界模型调用 → 校验后发布
发布控制 → 固定镜像 → 加锁及迁移 → 核对库版本和结构
                    → 私有候选 → 就绪与认证冒烟 → 切流 → 观察与回滚
```

## 2. 共用配置、接口和用户体验

| 契约 | 开发要求 |
|---|---|
| 服务端开关 | 建议 `DYNAMIC_ENGLISH_MODE=off` 或 `trusted_nonfinancial`。候选缺省为 `off`。API 与新闻预热共用开关，服务入口在缓存查询及任务入队前执行，worker 在调模型前再次检查。能力关闭时也屏蔽旧译文回放。 |
| 能力发现 | 建议 `GET /api/v1/localization/capabilities` 返回动态译文模式和展示策略版本，响应使用 `Cache-Control: no-store`。前端启动或策略变化时刷新，能力接口不可达时采用原文回退。 |
| 兼容发送 | 保留 `POST /api/v1/localization/english` 的排序、重复项和 `results`／`translations` 响应外形。动态关闭时，对需要翻译的项返回 `failed / TRANSLATION_DISABLED`、`text=null`、`retryable=false`。英文直通和确定性模板由客户端正常展示。新客户端遇到关闭状态时显示原文；旧客户端即使继续调用也不会产生模型请求。 |
| 展示和导出 | 未验证文本显示原文和对应语言标识。按钮、导航和已验词典可保留英文。原文 Markdown、Excel、打印导出可用，导出文件或界面明确标出原文。动态关闭或策略换代时清理前端动态缓存、取消轮询，并用代次校验拒绝迟到结果。 |

B 交付为翻译请求增加可选 `items`，单项为 `{source_type, source_id, source_revision, field}`。每次请求提交 `texts` 或 `items` 中的一种，沿用既有批量上限并按实际读取字节数限长。客户端提供的来源信息用于匹配后端记录。版本不符、无权限或字段超出允许范围时返回非重试结果。导出开始前刷新能力版本。部署关闭模式时更新全部可接流的后端，并用新前端验证预填的旧动态缓存不会被展示。

旧页面会在译文失败后显示提示，英文导出可能等待后抛错，因此服务端开关、原文回退和导出必须一并验收。 [服务入口](/Users/kaffy/Documents/TradingAgents/backend/app/services/english_localization_service.py:101) · [前端译文状态](/Users/kaffy/Documents/TradingAgents/frontend/src/utils/englishPresentation.js:206) · [Markdown 导出](/Users/kaffy/Documents/TradingAgents/frontend/src/utils/exportMarkdown.js:271) · [Excel 导出](/Users/kaffy/Documents/TradingAgents/frontend/src/utils/exportFundamentalsExcel.js:18) · [打印等待](/Users/kaffy/Documents/TradingAgents/frontend/src/views/PrintReportView.vue:255)

## 3. P0-1 · 跨进程模型预算

### 3.1 内容准入与任务流

1. 账号从鉴权依赖取值。页面需要动态译文时传业务内容引用，由后端按账号权限读取内容、核对来源版本和允许字段。旧的 `texts` 请求只走直通、确定性渲染或原文回退。用户提交的任意文字、模型草稿和无法分类内容保留原文。
2. 新闻预热传服务端已知的来源引用，保留触发账号，使用同一准入和预算。动态关闭时跳过预热；动态开启时，仅允许明确允许的非财务展示字段，财务事实仍走第四节。
3. 命中当前版本可信缓存后直接响应。未命中时先取得共享任务占用，同一账号和同一内容版本的轮询只查状态。继续沿用本地队列容量及并发保护。预算在任务取得执行槽、即将调用模型时预留，排队和状态查询不占付费预算。
4. 正常任务按服务端批大小合并。仅允许状态为 `failed_retryable`、达到冷却时间、剩余次数充足的原任务重试。重试资格和次数由共享状态原子更新，`retry=true` 不能把新输入拆成逐项任务。超限时继续显示原文和下一次允许尝试的时间。

直接入口与预热共享服务。现有报告生成的限流和并发逻辑可以复用错误处理方式，翻译预算使用独立命名和配置。 [翻译请求](/Users/kaffy/Documents/TradingAgents/backend/app/routers/localization.py:12) · [新闻预热](/Users/kaffy/Documents/TradingAgents/backend/app/routers/stocks.py:451) · [现有限流](/Users/kaffy/Documents/TradingAgents/backend/app/services/report_generation_budget.py:43)

### 3.2 共享预算与持久状态

建议以 **PostgreSQL 短事务**保存翻译预算。在当前规模下可直接复用连接和事务机制，并在应用或缓存进程重启后延续计数。全局桶在高负载时会竞争行锁，保持事务无网络 I/O，目标环境实测占用时长。

| 新增或复用 | 关键字段与约束 |
|---|---|
| `english_translation_budget_windows` | 主键 `(scope_type, scope_key, window_kind, window_start)`。范围为账号和全局。按数据库 UTC 时间划分分钟及日窗口，记录 `reserved_calls`，可按同一机制增设保守的 token 预留。窗口及预算参数由环境配置，生产候选必填正值。 |
| `english_translation_jobs` | 唯一键由账号、可信内容标识、来源版本、目标语言和策略版本组成。记录 `state`、`lease_id`、`lease_until`、`retry_count`、`next_retry_at` 和公开错误码。队列认领、到期和重试使用条件更新，晚到执行不得发布到新租约。 |
| `english_translations` | 复用既有 PostgreSQL 缓存。仅查询当前策略版本，缓存键绑定可信来源及版本。按配置设保留周期与容量监控，分批清理过期译文和任务。预算桶在窗口结束且不再用于核对时清理。 |

每次实际提供商调用预留 1 次。在同一事务核对任务租约，再按固定顺序检查并更新全局及账号的各窗口。任何窗口超限，回滚本次全部更新。数据库故障、锁超时、预留提交结果不明确时，当前任务停止发起模型调用。提供商超时或响应丢失时保留已预留次数。启用额外的提供商重试时，每次实际尝试重新经过同一门禁。限制翻译专用的最大输入和输出，记录提供商返回的 token 用量。 [翻译缓存模型](/Users/kaffy/Documents/TradingAgents/backend/app/models/english_translation.py:10) · [当前提供商调用](/Users/kaffy/Documents/TradingAgents/backend/app/llm/deepseek_client.py:151)

```python
# 设计示意。短事务结束后才执行网络调用。
async with sessions.begin() as db:
    await reserve_account_and_global_windows(db, actor, calls=1)
reply = await call_provider_once(bounded_batch)
```

预算拒绝使用逐项 `TRANSLATION_BUDGET_EXCEEDED`，可带 `retry_after_ms`；预算存储不可用使用 `TRANSLATION_BUDGET_UNAVAILABLE`。前端在指定等待期内停止重试并保留原文。混合批次允许已就绪结果继续返回。监控记录准入、拒绝、缓存命中、模型实际调用及 token，不写原始文本、认证信息或提供商原始响应。

## 4. P0-2 · 英文财务事实发布

### 4.1 发布路径

| 内容 | 英文产出 |
|---|---|
| 已校验财务事实 | 从现有事实或证据投影取证券、指标、报告期、比较基准、增减方向、数值、币种、单位、合并范围和出处。由代码选用受控英文模板，统一为页面、Markdown、Excel 及打印提供展示值。只有事实本身携带字段时才渲染对应说明。 |
| 审计、否定或风险声明 | 有正式结构化状态时，按已定义状态渲染。原文没有可靠状态映射时，显示有语言标识的原文。 |
| 自由研究正文及新闻 | 财务相关或无法可靠分类的文字保留原文。动态模型只用于服务端可判定的非财务展示字段。保留数字、日期、链接、证券代码和占位符检查，校验成功后才发布和写入缓存。 |

例如，已核验记录的指标为净利润、比较基准为同比、方向为下降、比例为 20% 时，模板生成 `Net profit decreased by 20% year over year.`。字段缺失或口径冲突时回退原文。发布准入以可验证事实和模板为准，展示投影与证据快照、原始财报和原始行情分开保存。

原文、模板和动态译文在内部展示契约中区分，可用 `presentation_source=original|template|dynamic_verified` 表示。每种导出读取同一投影，数值单元格仍保留原来的数值和单位，引用保留原页或链接。 [报告事实模型](/Users/kaffy/Documents/TradingAgents/backend/app/services/report_fact_publication.py:114) · [证据组装](/Users/kaffy/Documents/TradingAgents/backend/app/services/chat_evidence.py:61) · [现有翻译校验](/Users/kaffy/Documents/TradingAgents/backend/app/services/english_translation_service.py:57)

### 4.2 缓存换代

发布新的译文策略版本，键包含账号、可信来源版本、目标语言和策略版本。旧版 `en-v2` 退出所有在线读取和导出路径。新 worker 和前端只接受当前代结果；切换配置或版本时，停止旧任务结果进入当前代。旧库数据可保留供隔离复盘，清理计划独立执行。需要回滚应用时，候选矩阵中的回滚版本也须关闭旧译文发布。 [现有版本键](/Users/kaffy/Documents/TradingAgents/backend/app/services/english_translation_service.py:20) · [缓存读写](/Users/kaffy/Documents/TradingAgents/backend/app/services/english_localization_service.py:23)

## 5. P0-3 · 部署、严格就绪与回滚

### 5.1 发布顺序

1. 从干净提交构建固定镜像，生成发布清单，记录镜像标识、预期 Alembic head、启用能力和旧镜像。使用每环境互斥锁，阻止同一数据库和代理目标的并行发布。
2. 核对当前数据库版本、迁移计划、备份及恢复点，确认旧镜像兼容迁移后的扩展结构。旧服务继续接流。在运行环境采用 Alembic，生产及生产等价的验收配置强制 `ENABLE_CREATE_ALL=false`。
3. 从候选镜像运行一次迁移。迁移失败、超时、数据库版本或关键结构不符时立即退出发布流程。旧服务及流量保持可用。若目标迁移无法与旧版本并行，需单独演练维护窗口及恢复方案。
4. 迁移核对通过后启动私有候选。用候选的严格就绪接口及认证冒烟检验实际数据库和代理入口，确认通过的实例标识与发布清单一致后才切流。若同一 Compose 前端绑定唯一宿主端口，使用隔离候选端口或内部代理上游完成验证和切换。
5. 切流后观察错误率、会话读写、证据和断流恢复。失败时把代理切回已经验过的旧镜像。保留已迁移结构与新增数据。破坏性降级只能在独立恢复流程中按备份和数据保留方案执行。

将现有 `deploy_smoke_check.sh` 限定为明确隔离的环境，或拆为发布编排和只读冒烟。迁移失败的处理须发生在候选启动前。Compose 健康依赖可以提供辅助门禁，版本校验和切流由发布流程统一控制。 [当前脚本](/Users/kaffy/Documents/TradingAgents/scripts/deploy_smoke_check.sh:208) · [生产 Compose](/Users/kaffy/Documents/TradingAgents/docker-compose.yml:44) · [当前 staging 自动建表](/Users/kaffy/Documents/TradingAgents/docker-compose.staging.yml:96)

### 5.2 严格就绪接口

新增 `GET /api/v1/health/ready`。候选满足所有必需检查时返回 HTTP 200 和 `status=ready`。其他情况返回 HTTP 503 和有限原因码，例如 `DATABASE_UNAVAILABLE`、`SCHEMA_VERSION_MISMATCH`、`REQUIRED_SCHEMA_MISSING` 或 `REQUIRED_REDIS_UNAVAILABLE`。设探针总时限和 `Cache-Control: no-store`，响应不泄露连接信息。

- 连接目标 PostgreSQL，核对该镜像预期的 Alembic 版本和启用功能的关键表。主 Chat 还应核对轮次唯一约束及证据不可变触发器存在且启用。动态翻译启用时核对其预算、任务和缓存结构。
- Redis 在所启用的能力依赖它时属于必需项。其他可选依赖可作为诊断项。原探活保持诊断语义，启动与切流门禁必须使用严格就绪。
- 通过候选代理，用独立测试账号完成真实登录、创建会话、执行受控问答和读取轮次／证据。核对线上启用的问财报、行情与译文回退。认证冒烟与基础就绪分别记录。

[现有健康路由](/Users/kaffy/Documents/TradingAgents/backend/app/routers/health.py:34) · [轮次唯一约束](/Users/kaffy/Documents/TradingAgents/backend/alembic/versions/2026_11_09_0001_chat_turns.py:29) · [证据触发器及降级](/Users/kaffy/Documents/TradingAgents/backend/alembic/versions/2026_11_07_0001_chat_evidence_snapshots.py:29)

## 6. 验收矩阵

| ID | 环境与用例 | 必须观察到的结果 |
|---|---|---|
| A01 | 普通账号重复提交原 12×32 请求，预填旧错译，开启英文新闻、页面和导出 | 关闭模式下模型调用及新译文写入均为 **0**。旧错误译文未返回，页面、Markdown、Excel、打印有明确原文。 |
| B01 | 两个应用进程，共用 PostgreSQL；同账号交替请求，再用多个账号同时打满全局预算 | 两级计数均不超过测试配置，任一窗口拒绝时另一范围无本次增量，超限模型调用为 **0**。重启 worker 后额度延续。 |
| B02 | 新项带重试、并发重复提交、已失败项重试、预算库断开和提交应答丢失 | 新项不进入重试，重复项共享任务；只有已登记且满足资格的失败项能重试。无法确认预留成功时模型调用为 **0**。 |
| B03 | 模拟下降译成增长、否定变肯定、指标或期间互换、币种单位改写、同一数字换归属 | 关键事实由模板保持原义，无法核对的内容保留原文。页面、Markdown、Excel 和打印均不发布错误结果，错误结果不入缓存。旧缓存及迟到结果不能回流。 |
| D01 | 替代迁移返回 42、非零退出、超时或版本不符 | 退出非零。候选启动、切流和停止旧服务的次数均为 **0**。 |
| D02 | 迁移成功，但 DB 断开、关键表缺失、约束或触发器缺失、必需 Redis 失败 | 严格就绪返回 503。原探活即使返回 200，候选切流次数仍为 **0**。 |
| D03 | 生产等价容器、实际代理、真实登录和受控业务请求 | 迁移、版本、严格就绪和认证冒烟均通过才切流。回滚到旧镜像后，已有消息、轮次及证据保持可核对。 |

## 7. 开发拆分与放行

- **A1 翻译止损**。改 FastAPI 配置、翻译服务和新闻预热。同步完成 Vue 页面、模板与原文导出。用 A01 锁定行为。
- **A2 部署门禁**。与 A1 独立开发。改严格就绪、Compose 验收配置和发布编排。先通过 D01、D02 的故障注入，再用同一候选完成 D03。
- **B 动态翻译重启条件**。先落 PostgreSQL 预算和任务状态，再接可信内容引用、财务模板、版本化缓存与统一导出。B01 至 B03 通过后，才在隔离环境用真实模型和受控测试额度验收。运行预算参数由实际配额和负载测量决定。

本报告用于开发交接。当前候选仍暂缓上线。发布候选需附同一提交和镜像的复验记录、启用能力清单、迁移起止版本、故障注入结果及回滚证据。
