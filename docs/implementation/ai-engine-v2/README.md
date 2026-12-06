# 盘晓 V2：P0→P1 开发契约与可运行骨架

日期：2026-11-24（America/New_York）。**本轮是仓库级方案及可运行底座，不是完整 V2 上线。** 新模块未挂入 `app.main`，新页面组件未替换现有路由；未操作生产、续期预算或调用模型/供应商。现网个股分析独立通道、基础 Chat、问财报及全文的开关保持原样。

> 2026-11-29发布重排：首发范围与十轮交付以[盘晓AI助理Beta十轮上线计划](../../product/panxiao-ai-beta-ten-round-release-prd-2026-11-29.md)为准：R2真实取数、R3真实AI闭环、R8灰度、R10开放。计划及50项首发验收分别在`beta-ten-round-plan.v1.json`、`beta-release-acceptance.v1.json`，均尚未执行。原完整V2的120条及门禁保持，不把范围外失败改为通过；新Beta范围门禁仍须实施并真实验收，当前不构成放行。

> suggest33 修复增量：见 [六项修复与零模型事务闭环](r33-remediation.md)。公开答案/轮次ID现已统一UUID，新增依赖快照PIT目录及零模型PG提交回放；本README下方原“待接入”清单以该增量的明确范围为准，仍不具备生产接入条件。

> suggest34 修复增量：见 [状态、证据与 SSE 一致读取](r34-consistent-reads.md)。每次读取使用独立的只读 REPEATABLE READ 短事务，轮询结束即释放，再发送事件；未接入生产，死亡安全接管及120条真实应用验收仍待完成。

> suggest35 修复增量：见 [登记、领取及写事务清理](r35-write-cleanup.md)。四个写事务入口共用独立会话清理，提交后异常不留连接、不重置持久状态。R35-01已由suggest36独立复验关闭。

> suggest36 后续集成第一批：见 [受管零模型恢复与正式来源准备](r36-supervised-recovery-and-sources.md)。新增本机受管子进程退出后的单次模板恢复及服务器只读材料盘点；不是通用付费worker接管，正式来源准入和120条应用验收未通过，V2仍不接生产。

> 正式来源准备第二批：见 [来源只读适配与实际核验](official-source-adapter.md)。账户及网站展示授权的用户确认已完成；新增发布事件、整批行情与原始归档的真实准入器对照。136项后端与34项参考通过，供应商输入仍为合成测试。服务器行业V2采集/发布记录为0，具体协议文件、正式profile、真实来源准入及120条应用仍待验收，未接生产。

> suggest37后续：见 [来源到答案的私有收盘记录链](r37-source-application.md)。R37原受管零模型恢复与来源只读适配已在本地范围独立通过。本批新增owner绑定数据包、受控收盘事实、私有应用接线及原件重验回放；未知来源时间保留为空并输出部分回答。新增接线待独立复验，正式实料、其他业务任务、120条与生产仍未验收。

> suggest38修复：见 [交付元数据与可信来源绑定](r38-delivery-binding.md)。提交和回放共用状态/覆盖/任务/动作/版本校验，结构合法但来源不符时统一拒绝。原4红反例修复后通过，新增15项永久回归；R38-01已由suggest39独立复验关闭，V2不接生产。

> 2026-11-29首批历史执行：见 [120条逐项应用结果与口径](application-execution-20261129.md)。原夹具结果2通过/113失败/5阻塞、85/35来源分类予以保留。R38-01现已由suggest39独立关闭。

> suggest39开发增量：见 [非行情交付与逐断言依赖](r39-nonmarket-delivery.md)。原120条22通过/90失败/8阻塞已由suggest40独立复现，R39-01依赖结构与分层可关闭；42条包含正式来源断言，真实材料仍未验收，不是授权豁免。

> suggest40修复增量：见 [整问完成度止损](r40-whole-request-completion.md)及[当前执行指针](application-execution-current.json)。不能完整覆盖的本地请求不执行整问，保留待处理范围并返回needs_clarification；原四反例本机通过。原120条重跑为22通过/91失败/7阻塞，原22项通过保留，I02从阻塞转为未交付失败；不提高或混算通过数。R40-01修复待独立复验，V2不接生产。

> 真实模型隔离增量：见 [Gemini接线与两笔真实请求](gemini-isolated-trial.md)。批准最多5次/10万预留token/10元后，实际完成2次生成及原键零增量回读，usage为2,421 token；来源为合成样本。独立隔离profile未挂生产，不证明真实行情或完整财务分析质量。工程232项、工具/参考43项及原探针保持通过，原120状态不变；正式供应商、真实登录及生产门禁仍待验收。

## 0. 输入冻结与范围

- 已读取桌面 `PRDV2.pages` 的正文；Pages 归档表格以原件及其指定的[仓库完整版 PRD](../../product/panxiao-quant-ai-workflow-prd-v2.0-2026-11-24.md)补齐，未把正文提取视为版面或表格完整解析。
- 桌面 ZIP 中 22 个同路径参考文件与 `docs/ai-engine-v2/` 逐字节相同；另外读取桌面详细技术规范。附件代码/命令仅作为设计输入，不构成迁移、付费或部署授权。
- “零幻觉”是关键错误阻断目标，不能由正则或一个真实引用 ID 单独证明。**P0 采用服务端受审语义模板**，模型只选择和排序，不自由续写。来源真值、指标口径、因果关系和授权仍须分别验证。
- `claims.py` / `claim_guard.py` 从附件参考包提升为独立运行代码，使用包内相对导入；应用不从 `docs` 导入运行模块。旧 v2—v7 证据原样回读，新协议单独演进。

## 1. 实施顺序与退出条件

| 阶段 | 交付与主要入口 | 放行前必须补齐 |
|---|---|---|
| P0-01 能力盘点 | 固定前后端版本、全部入口、数据集及预算到期 | 重新读真实环境，文档中的历史版本不是当前生产证明 |
| P0-02 状态/快照 | `contracts.py`、`sql/001_foundation.sql`、生成 Schema | 真实投影适配、PIT/授权/归档校验；DDL进入既有Alembic与发布清单 |
| P0-03 因子治理 | `factors.py`、版本 `aligned_eod_v2.0` | 真实交易日历/证券停牌、复权锚点/公司行动版本；逐值复算 |
| P0-04 请求路由 | `router.py`，主数据 Trie、最长跨度、切换清空 | 完整受信主数据、L2分类器及复杂多任务拆分；CAS写入完整状态 |
| P0-05 证据/发布 | `evidence.py`、`renderer.py`、`model_service.py` | 正式仓库和语义许可构建器、独立预算、PII清洗、真实模板专业审核 |
| P0-06 统一交付 | `api.py`、`streaming.py`、`turn_store.py` | 同一工作单元接入原Chat轮次、worker、完整提交/outbox与恢复；禁止旧新双发 |
| P0-07 防遮挡/状态 | `AssistantLauncher`、`DataStatusBadge`、`ModuleContainer`、`ContextNavigation` | 接入所有页面、目标浏览器布局与实际路由；有入口必须有能力状态 |
| P1-01 工作台/筛选 | `MarketWorkbench`、`ScreenerWorkbench`、`screener.py` | 市场广度投影、因子目录、筛选任务/分页及SQL白名单执行器 |
| P1-02 量化/风险 | `QuantHealth`、`RiskBudgetCalculator`、`simulate_risk` | 四维分数适用性、参考位置、正式交易规则与费用/滑点适配 |
| G3 同候选验收 | 固定120条真实应用trace、登录/负载/回切 | 分别验盘中与收盘、跨账号、丢响应、两个交易日；独立签核 |

**现有风险仍需接入修复**：`technical_indicator_service.py` 当前逐列压缩 OHLCV，并用短样本极值充当长窗口极值；本轮新增因子核没有偷偷替换所有旧调用者。`App.vue` 的旧悬浮入口、旧导航及基础 Chat 也尚未替换，不能声称本轮已修好现网遮挡或全场景路由。

```mermaid
flowchart TD
    U[请求与页面引用] --> A[现有认证/所有者/幂等与上下文CAS]
    A --> L[L1主数据与高确定性规则]
    L -->|复杂或多任务| C[L2分类器与槽位复核：待接入]
    L --> P[服务器任务/能力合同]
    C --> P
    P --> B[同一正式快照与PIT重载]
    B --> Q[确定性计算]
    B --> R[同范围支持/反证双路检索]
    Q --> E[事实、缺项、冲突与语义许可]
    R --> E
    E --> T[纯模板基线]
    E -->|独立预算批准| M[受限模型候选]
    M --> G[完整候选校验与数值渲染]
    G -->|拒绝/402/超时| T
    G --> D[答案/证据/outbox同事务提交]
    T --> D
    D --> S[SSE进度与已提交正文；重连只读]
```

## 2. 冻结契约：六状态与数据包

### 2.1 状态字典

| 公共字段 | 冻结值 | 负责方 |
|---|---|---|
| trading_status | preopen/auction/continuous/break/closed/holiday/suspended/unknown | 日期化交易日历与证券事件 |
| freshness | live_verified/delayed/eod_current/stale/unknown | 来源时点、数据集SLA、发布批次 |
| completeness | complete/partial/unavailable/not_applicable | 模块事实装配 |
| execution_status | queued/running/succeeded/failed/cancelled | 服务端任务执行器 |
| answer_completeness | answered/partial/needs_clarification/unavailable | 逐子任务核定 |
| model_status | enabled/disabled/quota_limited/provider_error | 服务器能力/预算/供应商结果 |

原参考包字段 `session_state/execution_state/fulfillment_state/model_state` 分别映射到上述 `trading_status/execution_status/answer_completeness/model_status`。内层 Claim 协议保留参考版本，外层统一 `StandardDataPacket`；适配器显式映射，不同时写两份可互相覆盖的权威状态。

`StandardDataPacket[T]` 必含 `snapshot_id/entity_id/trade_date/source_time/fetch_time/available_time/as_of/coverage_ratio/degrade_reason/evidence_refs/source_revision/data` 及六状态。`coverage_ratio` 是 `{valid:9,eligible:31,scope_label:"行业"}`，不是已舍入百分比或不可计算字符串。分母为零显示未知。门槛按整数交叉乘法，不将 89.96% 四舍五入后放行。

时间使用带时区 UTC；展示北京时间。`source_time` 可空，空时不能标实时；抓取时间不能替代源时间。`available_time/source_time/fetch_time` 均不可晚于研究截止；交易日按中国时区核对。历史财务/复权版本还须在仓库层核验原始披露、首次可得、发布与修订链，Pydantic 不能证明输入时间是真的。

DDL 位于 [`sql/001_foundation.sql`](sql/001_foundation.sql)：

- 不可变 `data_snapshots`：来源归档摘要、正式准入引用、独立状态、覆盖、原因与原始包。
- `conversation_state`：现有 `chat_sessions/app_users` 外键、owner、revision、active_scope/symbol、TTL；非个股范围不能留 active_symbol。
- `turn_requests`：唯一 `(owner_id,idempotency_key)` 与单独 `request_hash`，**不能把 hash 放进唯一键而容许同键不同内容再建任务**。
- `answer_commits`：答案、绑定快照、payload摘要；禁止 UPDATE。
- `dispatch_outbox` 与公开 `outbox` 分离；私有派发不能污染用户SSE序号。
- `model_call_reservations`：关联已有独立预算账本，不是新预算权威；最多两次调用，包括任何修复/重试。未知请求持有预留，不能退回后盲重试。

DDL 是待评审 SQL，**未登记为生产 Alembic head**。不提供破坏性 DOWN；已有审计及答案不删除。数据库角色最小授权、表级只读、归档校验和签名来源仍须在部署前配置，触发器不能阻止管理员篡改。

### 2.2 因子清洗与口径

可运行代码见 [`factors.py`](../../../backend/app/ai_engine_v2/factors.py)，逻辑为：

```python
# 单一证券、截止时点、源修订、复权版本已由可信适配器锁定
aligned = calendar[['trade_date']].merge(
    bars, on='trade_date', how='left', validate='one_to_one')
# 校验日期、重复行、有限正OHLC、量非负、可得时间、复权版本
# 将不合格整行置为 NA 并保留该交易日；不 dropna、不 ffill、不填 0
# MA(N) 要 N 根连续合格行；收益/波动率(N) 要 N+1 根固定交易日端点
```

停牌单列 `SUSPENDED`，不借下一根补足窗口。最新行无收盘价时结果为 null，不将前一天收益记到最新日期。短窗口不使用完整窗口名称。金额和最终渲染用 `Decimal`；波动率的对数与样本标准差用未提前舍入的浮点，保存版本与参数。

PE仅合格正值，亏损/不适用/缺失为NULL并保留原因：`ORDER BY pe_ttm ASC NULLS LAST`，禁止 `COALESCE(pe_ttm,0)`。大单派生口径固定 `(buy_lg-sell_lg)+(buy_elg-sell_elg)`，万元转CNY元；与供应商 `net_mf_amount` 是不同指标，不能互为回退。实际字段和授权应按[Tushare资金流向文档](https://tushare.pro/document/2?doc_id=170)复核。

## 3. AI四个核心模块

### 3.1 L1路由与消歧

[`router.py`](../../../backend/app/ai_engine_v2/router.py) 提供 `MasterIndex` / `l1_route`。主数据实体带版本、有效期、全交易所身份及经过准入的别名；完整简称优先最长跨度，因此“平安银行”不被“平安”别名拆开。歧义别名返回结构化候选，清空旧证券；后缀与主数据冲突时澄清，不按代码前缀猜交易所。

市场、行业、跨公司、排名问题清理旧 `active_symbol`；唯一且未过期的结构化证券才能用于“它”指代。行业追问可保留上轮排行窗口，不能带旧公司的财务和计划。页面引用只有在本轮显式附带且经过服务端验证后参与优先级。

当前 L1 是高确定性单任务基线，**尚未接完整L2、复杂复合问题拆解、真实全A词典或改名/退市库**；未理解的请求输出待分类状态，不进入旧研究链路。上线前以正式主数据、固定硬件测 p95/p99，目标热L1 p99<50ms；代码中的截止保护不等于性能验收已经达标。

状态迁移采用 `previous.revision → proposed.revision`。`turn_store.py` 已实现登记及revision CAS的真实PG底座；将路由结果、TTL与全部确认槽位写入同一事务仍是接入任务，不能在异步旧答案完成时覆盖新对象。

### 3.2 Evidence Assembler

[`evidence.py`](../../../backend/app/ai_engine_v2/evidence.py) 只接受 `EvidenceRequest(entity_id,snapshot_id)`。HTTP额外因子/报价字段返回422，不“先信后过滤”。可信仓库必须重载所有权、正式发布、原始归档及权限；合成夹具不得发布。

支持与反证两路共享同一个不可变 `SearchScope`（owner/entity/snapshot/as_of/capabilities），每路最多8条并限时。检索只能从已准入事实目录选择，伪造记录即使借用真实 fact_id 也被丢弃；检索结果不能创造事实ID。

程序提供一条明确的“价格区间表现为正、已披露利润为负”的跨维度张力规则，输出 `conflict_id/rule_id/relation/support_refs/counter_refs/confirmed_at/limitation_code`。它不是同期间逻辑矛盾，不解释因果，也不判断股票好坏。资金背离、MACD背离及现金质量等其余规则尚需单独实现、完整输入和专业验收，不用简单正负号冒充。

没有反证与反证检索失败分别记录 `searched_no_qualified_counter/search_unavailable`。冲突只是输入，须经过服务端语义许可构建器才能成为发布论断。

### 3.3 占位符渲染与Guardrail

完整模型Schema见生成的 `AnswerProposal.schema.json`。Claim采用参考包的 `evidence_refs`，即用户要求的 `fact_refs` 语义；不另加一个可与其不一致的列表。每个 Claim 绑定主体、任务、谓词、模板、证据与冲突ID；模型不能设置完成度或能力状态。

```python
from app.ai_engine_v2.renderer import render_and_guardrail
result = render_and_guardrail(llm_json, trusted_facts)
# trusted_facts必须来自服务器正式快照，不从HTTP JSON构造
# result.fallback=True 时只能发布重新渲染的受审模板或证据缺失提示
```

顺序：唯一键JSON解析及大小限制→严格Schema→对象/时间/单位/能力→引用闭包和反证→裸数值→受审文本精确匹配→Decimal渲染。校验失败整体拒绝模型候选，原错金额不进入正文、引用或快照。模板兜底也经过同一事实校验，不能凭原始片段拼接成降级答案。

裸数字检测包含Unicode Number、全角和中文数字；严格模式会拒绝含“一般”等字样的自由文本，这是明确代价。因此模型仅选择受审模板，数字证券名/MA20等标签通过受控引用呈现。一个合法 fact_id 不能授权任何因果句；“资金流入证明盈利改善”即便引用真实，也被模板/谓词不匹配拦截。

402和超时走 `model_service.explain`，不自动重试；保留核验事实，模型状态为 provider_error。`ReservedModelCall` 是未接通的生产端口：必须先独立准入、准确tokenizer计数、用户/全局同事务预留、写dispatched再网络调用并结算。当前个股用Redis次数保护的旧独立通道不能冒充该统一token预算账本，也不能借Key开放基础Chat。

### 3.4 SSE安全与事务提交

[`streaming.py`](../../../backend/app/ai_engine_v2/streaming.py) 的 `SafeCandidateBuffer.feed()` 对任何半截JSON、UTF-8或占位符均不释放正文；`finish()` 对完整候选校验及渲染。实际视觉流式顺序是：立即状态事件→缓冲模型候选→完整校验→答案/证据/outbox同事务提交→已提交块逐步显示。

**没有“先放出前半句、发现后半句错再撤回”路径**。只做 `{{ref:` 截断等待无法保证跨块反证、语义和数字安全，所以不采用生模型token透传。

POST与JSON共用 `runtime.accept`；GET事件只回放同一run。`Last-Event-ID`绑定run与seq；重放按run+seq去重，非法/错run/未来cursor返回409。done只有关联已提交答案时才合法；连接EOF/进度事件不能视为完成。取消订阅不等于供应商取消，未知收费状态保留。

## 4. Vue 3 + TypeScript 页面骨架

位于 `frontend/src/components/v2/`，共同类型在 `frontend/src/types/aiEngineV2.ts`；不为这批骨架重写全站或升级依赖。

| 文件 | 实现与接入要求 |
|---|---|
| ContextNavigation | 看盘/选股/自选/研究记录；账户另入口，移动底栏有安全区。`/screener`正式路由尚未注册，不能直接挂上制造死链接 |
| AssistantLauncher | 默认边缘迷你胶囊，可展开/收起；根容器动态预留48/112px侧轨，按钮尺寸在预留轨内，不依靠仅底部padding挡住报价。所有旧固定定位元素仍需浏览器实测 |
| DataStatusBadge | 分别显示交易状态、新鲜度、日期、真实覆盖；不再用单圆点合并健康状态 |
| ModuleContainer | 各模块独立加载/错误/重试/替代操作；日线缺失不藏报价与新闻 |
| MarketWorkbench | 广度、量能、沪深300背景、行业样本等权、自选；资金资料为空不绘图。涨跌分布条仅将服务端计数映射为显示宽度，真实统计投影和指数图仍由受信适配器提供，不造数据 |
| ScreenerWorkbench | NL→白名单DSL草稿→可编辑表单→确认→执行，编辑后确认失效；丢执行响应保留原key。结果插槽呈现候选及排除原因 |
| QuantHealth | 合格维度不足3只画分项条；不补0。≥3时向雷达插槽只传合格维度，缺项仍明示，不能画假完整四边形或重分权重 |
| PositionRuler / DecisionDetail | 展示服务端位置、名义口径及个股模块顺序；无效偏移不绘制，保留N/A与证据插槽 |
| RiskBudgetCalculator | 用户完整输入后向服务器提交字符串参数；前端不计算数量。规则、费用、名义价格及失效情景由服务器核验 |

`api/aiEngineV2.ts` 只带 `entity_id/snapshot_id/filter_task_id` 引用；提问POST使用保留的TurnTicket，重连只GET，不自动产生新Key。页面引用不是事实或授权。现有route只有CN/裸代码时需主数据解析，不能由前端猜交易所。

导航与悬浮入口的正式接入要同批替换 `App.vue/AppHeader/BottomTabBar`，清除旧悬浮元素，再适配 `ChatCopilotView` 的V2端口；不可同时保留两个入口/两次发送。未灰度时原页面行为保持原样。

风险测算核 `simulate_risk` 使用Decimal约束 `情景价格损失+费用+滑点 <= 资本×用户风险比例`，再约束现金与单股占用。最小数量/递增数量来自日期化规则参数，不写死所有A股一个申报单位。不能满足最小数量返回0/不可执行，不提高用户风险比例；停牌、T+1、未完成结算和实际可卖量由正式规则/账户适配检查。未接账户不声称已核实持仓或可卖量。`PositionRuler`已提供只读参考尺：价格、名义口径及位置偏移均由服务器提供；真正的价位算法、复权转换及正式费用/规则适配仍待P1。

## 5. 联调接口与错误码

命名按本轮要求冻结为 `/api/v2`；已有文档的 `/api/v1/workbench` 仅为历史建议，不双发执行。`api.py`可生成真实OpenAPI的Chat基础路径；工作台/筛选/计划为待挂接合同，不能把清单当成已注册能力。

| 方法/路径 | 入参 | 出参/边界 | 状态 |
|---|---|---|---|
| GET /api/v2/capabilities | 现有认证用户 | 各模块数据资格、模型解释资格、版本及关闭原因，不含Key | 待适配现有capabilities |
| GET /api/v2/workbench/market | scope/snapshot_id | 按模块 StandardDataPacket；有数据可partial200 | 待正式投影 |
| GET /api/v2/factors/catalog | 因子版/市场 | 白名单字段、单位、窗口、可用性/适用性 | 待目录 |
| POST /api/v2/screener/parse | query/entity_id/snapshot_id | DSL草稿、未支持项、待确认；不执行 | 有限本地parse_preview核，HTTP待适配 |
| POST /api/v2/screener/tasks | 已确认ScreenDSL + Idempotency-Key | 202 task_id、hash、快照、版本 | 待持久任务 |
| GET /api/v2/screener/tasks/{id} | owner/cursor | 候选、命中因子、排除原因、原快照 | 待适配 |
| GET /api/v2/stocks/{entity_id}/diagnosis | snapshot/horizon | 分项体检/位置/证据；复杂ID用查询参数或URL编码 | 待适配 |
| POST /api/v2/plans/simulate | 用户参数+snapshot_id | 数量/预算/公式/规则版/限制；不下单 | Decimal核已提供，HTTP/规则待适配 |
| POST /api/v2/chat/turns | ChatRequest + Idempotency-Key(UUID) | 202 run_id/status_url；同键原payload恢复同run | router工厂/PG登记核 |
| POST /api/v2/chat/stream | 同上 | 同一run的SSE，X-Run-ID；模型原文不可直出 | router工厂 |
| GET /api/v2/chat/runs/{id} | owner | 六状态/结果/last_seq，历史验证摘要 | runtime端口 |
| GET /api/v2/chat/runs/{id}/events | Last-Event-ID可选 | 状态/answer_committed/done/failed，重连零生成 | router工厂 |
| GET /api/v2/chat/runs/{id}/evidence | owner | 原快照/归档定位/版本/公式，核验摘要 | runtime端口 |

所有状态与证据读取都校验owner；不因UUID难猜省略权限。登记的SHA绑定query、会话、期望版本和页面引用。对同owner+key内容变化返回409；两个worker同键只登记一个派发。无请求/模型事务跨外部I/O长持锁。

| HTTP | error_code示例 | 可否重试 |
|---|---|---|
| 401 | AUTH_REQUIRED | 完成登录后按原key恢复 |
| 403/404 | EVIDENCE_OWNER_MISMATCH / CHAT_SESSION_NOT_AVAILABLE | 不披露别人的对象内容 |
| 409 | IDEMPOTENCY_PAYLOAD_CONFLICT / CONTEXT_VERSION_CONFLICT / EVENT_CURSOR_MISMATCH | 查询原run或显式确认新任务，不能自动新key |
| 422 | 请求额外因子、错误类型、未知DSL字段 | 修改输入；不产生供应商调用 |
| 429 | QUOTA_EXCEEDED | 仅服务端登记的可重试项，不能绕预算 |
| 503 | DATA_NOT_PUBLISHED / SOURCE_NOT_ENTITLED / RUNTIME_NOT_CONFIGURED | 说明具体能力/来源缺口；独立模块可仍200/partial |
| 业务partial200 | INSUFFICIENT_CONTIGUOUS_BARS / MODULE_TIMEOUT / MODEL_PAYMENT_REQUIRED | 保留合格事实；不能写“完整分析成功” |

外部资料/JSON/查询均为不可信输入；无 `eval/exec`、无模型SQL，SQL标识符由白名单编译且值参数化，链接由归档服务提供而非模型拼接。低信任新闻指令不进入system角色；模型只能选择受审模板。脱敏、消息大小、工具权限、Redis/DB故障与预算保留必须在真实适配器验收，接口签名不能替代安全实现。

## 6. 测试与CI/CD门禁

五项阻断用例已在 `backend/tests/test_ai_engine_v2_foundation.py`：裸数值/未知ID/语义不支持→模板；伪造前端因素→422；歧义证券→候选并清上下文；报价/新闻存活且日线单独失败；402/超时→一次调用后模板、无重试。另覆盖每个UTF-8/占位符切分点、PIT/复权/日历行、亏损PE、覆盖边界和筛选确认。

`test_ai_engine_v2_postgres.py` 仅允许显式私有Unix socket或CI内固定隔离库：两个独立会话同键一个派发、同键换内容409、跨账号拒绝、版本竞争回滚。使用真实PG引擎和最小合成用户/会话表，**不是生产账号授权或两个实际worker进程验收**。

执行：

```bash
PYTHONPATH=backend backend/.venv/bin/python -m pytest -q backend/tests/test_ai_engine_v2_foundation.py
backend/.venv/bin/python -m pytest -q docs/ai-engine-v2/reference/test_contracts.py
cd frontend && npm test && npm run build
```

隔离库：设置 `TRADING_V2_PG_SOCKET=/private/tmp/panxiao-ai-v2-pg.<唯一目录>/socket`，角色/数据库`v2_test`、端口54731；只创建在此临时库的合成表。未配置时本地PG测试明确skip，不能将skip计入通过；CI有固定服务，不容许用生产URL替代。

工作流 `.github/workflows/ai-engine-v2-contracts.yml` 不注入生产/模型Key，不部署。直接依赖版本固定，**尚不是传递依赖哈希锁**；生产需补完整锁、SBOM、审计，CI action与Postgres镜像也须冻结审核SHA/digest。新TS组件通过Vitest编译与行为测试，不等于已完成全仓TypeScript静态类型检查或目标浏览器布局验收。

正式应用门禁：

```bash
python scripts/check_ai_engine_v2_release.py \
 --observations artifacts/application-observations.json \
 --artifacts artifacts --candidate '<同一冻结候选摘要>'
```

沿用附件120条定义，强制完整执行回执、候选一致、夹具摘要、P0全零，再检查每份trace文件SHA-256与路径归属。**未提供回执必须失败**；不生成假的全绿observations。该脚本不能证明trace内容真实性，须受保护CI签名、独立评审及真实环境验收。PR单测不是120条应用盲测，更不是线上准确率。

最终放行按：单测与SQL隔离→真实主数据和来源逐值核对→同候选登录/新旧SSE与JSON统一→丢响应/双worker/跨账号/取消及未知费用→固定负载→实际代理回切/旧证据兼容→两个交易日→独立签核。各能力独立开关；不能因基础Chat通过顺带开放财报、全文或回测。

实现依据：[Pydantic严格模式](https://pydantic.dev/docs/validation/latest/concepts/strict_mode/)、[PostgreSQL INSERT/ON CONFLICT](https://www.postgresql.org/docs/17/sql-insert.html)、[FastAPI StreamingResponse](https://fastapi.tiangolo.com/advanced/custom-response/#streamingresponse)、[pandas对齐与保留NA](https://pandas.pydata.org/docs/reference/api/pandas.DataFrame.reindex.html)。
