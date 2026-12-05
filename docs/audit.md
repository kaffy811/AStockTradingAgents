# TradingAgents / 盘晓 Chatbot 阶段 0 只读审计

审计日期：2026-12-04。范围：面向A股新手的主聊天链路；不是部署批准，不包含阶段1—5实现。

## 1. 审计结论与基线

**四个案例的问题均有当前工作树代码依据，并已在禁用网络/模型/数据库的隔离条件下执行相关现有路径。症结不仅是路由：还包括能力开关提前拦截、任务粒度与取数/输出粒度不匹配，以及缺少“有用性”验收。**

- 代码根目录：`/Users/kaffy/Documents/TradingAgents`。
- 开始审计时分支：`release/demo-staging`；HEAD：`e457475a99ac`；有916个已修改或未跟踪路径。**结论针对当前工作树，不等同于该HEAD，也未证明与线上镜像一致。**
- 本阶段独立分支：`codex/chatbot-phase0-audit-20261204`。保留原有未提交内容；本阶段只新增此报告，不修改、删除业务代码、数据源、API、配置或测试文件。
- 使用合成行情、合成新闻和内存主数据替身；数据库参数指向不可用的隔离地址，阻断 `socket.connect/getaddrinfo`；模型工厂设为禁止调用。有效复现网络尝试0、模型调用0、无业务数据库写入。内存函数替换仅在审计子进程内有效。
- **不是线上登录回归**，也未访问服务器、行情供应商或模型服务。供应商权限、真实缓存内容、生产有效开关、真实财务覆盖均未验证，不能把数据缺失归因于供应商权限。
- 26项选定的现有测试通过；这不是300条基线，更不是四案例达到新验收标准。

案例1有一个必须澄清的事实：当前代码已能把原句识别为投教，**未复现“误入持仓合规风险模板”**；实际复现的是固定短句开头和正文过浅。不能为了符合问题描述，虚构一个不存在的错误分支。

## 2. 现有架构与实际入口

```mermaid
flowchart TD
  UI[ChatCopilotView / ChatMessageList] --> API[frontend api/chat.js]
  API --> HTTP[routers/chat.py 同步与SSE]
  HTTP --> TURN[ChatTurnService 认领/执行/提交/历史]
  TURN --> ORCH[chat_orchestrator.process_message]
  ORCH --> GATE{report_qa开关 + 文本关键词判断}
  GATE -->|命中且关闭| DENY[直接返回问财报已下线]
  GATE -->|未命中| ROUTE[RequestPlan + QueryFrame 规则]
  ROUTE -->|投教| EDU[financial_concept_service 静态定义 / 条件性模型解释]
  ROUTE -->|行情/近况/新闻| RUNTIME[chat_request_runtime]
  RUNTIME --> QUOTE[报价工具 + 行情证据校验]
  RUNTIME --> OVERVIEW[固定近况组装: 报价/日线/消息]
  OVERVIEW --> NEWS[company_news_digest 默认72小时 + 字面提及过滤]
  ROUTE -->|research| REGEX[第二组报告/EOD/主题规则]
  REGEX --> EOD[TushareEodGateway 整公司快照]
  EOD --> EODFMT[固定整页模板 + 专用数值校验]
  REGEX --> LEGACY[RuleBasedPlanner / SkillRegistry / classify_intent]
  LEGACY --> RAG[检索/审核 + generate_answer]
  RAG --> FACT[无verified_facts则固定降级; 有事实则受限断言]
  EDU --> COMMIT[服务端提交结果/证据/任务状态]
  QUOTE --> COMMIT
  OVERVIEW --> COMMIT
  EODFMT --> COMMIT
  FACT --> COMMIT
  COMMIT --> SSE[SSE状态与提交结果]
  SSE --> TEXT[publicResearchText + Markdown + 页脚]
  TEXT --> UI
```

### 2.1 入口、编排与置信度

| 位置（行号为本次工作树） | 当前职责 | 审计发现 |
|---|---|---|
| `frontend/src/api/chat.js:89`、`:164`以后 | 同步消息与流式消息 | 仍调用`/chat/sessions/.../messages`，没有直接改用新AI引擎协议 |
| `backend/app/routers/__init__.py:13`；`routers/chat.py:248`、`:270` | HTTP入口 | 同步/SSE均把`process_message`交给ChatTurnService |
| `backend/app/services/chat_turn_service.py:168` | 提交答案与历史 | 能保存结果；本次未连数据库验证并发与所有权，不声称无此机制 |
| `backend/app/agents/chat_orchestrator.py:1931`、`:1992` | 主入口与实际dispatch | 财报判断在两处先于正常理解执行；后续还有多套意图判断 |
| `backend/app/agents/chat_request_router.py:64`、`:133` | Pydantic RequestPlan与规则 | 有工具白名单、reason_code和主体需求；没有用户要求的任务类型×实体范围×槽位×校准置信度统一QueryPlan |
| `backend/app/agents/chat_query_understanding.py:36`、`:44` | goal/scope/subject及指代 | 有口语与裸名称支持，不能说完全没有理解层；专业词与残余语法会影响能否进入教育路径 |
| `backend/app/agents/intent_decision_agent.py:91`、`:105` | 另一套7类决策 | confidence默认0.9，部分分支写1.0；不是校准后的概率，且在主入口多次早退之后才可能执行 |
| `backend/app/agents/chat_planner/rule_based_planner.py:62` | 复合任务计划 | 纯规则；MAX_STEPS=5是步骤上限，不等于每Agent最多5工具 |
| `backend/app/agents/chat_skills/registry.py:128` | 技能优先级选第一个匹配 | 与前置RequestPlan、EOD规则、决策分类并存；理解与执行契约没有完全统一 |

**LangGraph核实**：仓库有`agents/langgraph_analysis_graph.py:422`构建的分析图，但当前审计的Chat入口由Python编排器+规则Planner+SkillRegistry执行，不能因为项目安装了LangGraph/LangChain就称其已采用目标Supervisor架构。`app/ai_engine_v2/`也已有主数据、证据、渲染等实现，例如`router.py:102`、`renderer.py:59`；主聊天入口未直接调用这些模块。本次不审计其全部私有运行路径，也不建议另造第三套并行系统。

### 2.2 Prompt、工具、模板和开关清单

| 类别 | 关键位置 | 当前行为及边界 |
|---|---|---|
| 通用研究Prompt | `agents/chat_llm_answerer.py:64` | 强制五段结构；`:78`要求部分决策问题以合规话术开头；与纯知识/单指标任务所需格式不同 |
| 投教Prompt | `services/financial_concept_service.py:115` | 已有开放通识模型分支，但已知词条提前返回，且必须通过严格残余语法门槛才能到达 |
| 技能说明/工具声明 | `agents/chat_skills/specs/*.json` | 例如通用技能`:10`—`:18`声明2个必需+4个可选工具，不符合目标每子Agent≤5的统一要求；本次未证明所有执行路径有统一硬计数 |
| 全局工具注册 | `agents/chat_orchestrator.py:159`—`:178` | 注册行情、日线、消息、报告、行业、自选及搜索工具，共14种；注册存在不等于来源获准/数据可用 |
| 行情证据 | `services/chat_market_evidence.py:26`、`:113` | 已有evidence_id、值、单位、时点、来源、公式依赖、哈希与主体核对；不是完全无账本 |
| EOD证据/校验 | `services/stock_eod_numeric_validation.py:63`、`:117` | 独立的请求内证据和数值断言；与行情证据、通用FinancialFact、新引擎证据并非一套统一记录 |
| 通用模型受限输出 | `agents/grounded_financial_answer.py:142`、`:156` | 只允许复制已有事实，清空自由分析；未区分知识解释与证券事实解释的统一契约 |
| EOD整页模板 | `agents/chat_orchestrator.py:1466`—`:1478` | 无论单指标还是综合问法，都组装七个标题，空模块填暂缺，附内部架构限制 |
| 财报隔离开关 | `core/report_qa_access.py:11`、`:19`、`:43` | 问题内容判断及API中间件；当前文本分类过宽，影响无文档的教育问法 |
| 结构化财务/PDF耦合 | `services/company_financial_question_service.py:27`—`:36` | 该问答路径直接受report_qa开关控制并依赖报告准备；不能视为独立指标工具 |
| 配置 | `core/config.py:124`—`:128`、`:259`、`:296` | chat运行模式、agent执行模式、report_qa、ai_enabled分散；静态默认值不代表生产有效值 |
| 用户可见能力 | `agents/chat_request_router.py:50` | 有能力清单，但semantic_planner_enabled固定false，缺独立核心财务指标能力状态 |
| 合规/清洗 | `agents/financial_safety_postprocessor.py:108`、`:158`、`:241` | 多种正则替换与上下文键判断；不是贯穿全链路的逐值ledger比对 |
| 页脚 | `agents/chat_orchestrator.py:84`、`:2124`；`ChatCopilotView.vue:89` | 后端多处追加，前端已有统一页脚；不是单纯“增加一个页脚”就能解决 |

### 2.3 已有保护应保留

- 主数据解析、白名单、行情主体/单位/时点校验、请求内数值证据、不可用任务状态已有实现，不能为提高空答率而绕过。
- SSE现有`chat_streaming.py:171`—`:179`会过滤中间答案事件并保存最终候选；不能未经验证就指控所有供应商token均直接流给用户。
- 前端`ChatMessageList.vue:308`已有标准声明移除，`:128`实际调用；但无法消除正文内的架构术语与任务无关的安全段落。
- 既有源码和大量未提交改动需先固化可重现基线；后续分支必须只提交各阶段授权变更，不能顺手提交历史工作。

## 3. 四个失败案例：实测、位置与根因

### F01：PB低就一定低估吗？

**执行结果**：`route=financial_education`，`fulfillment=fulfilled`；工具0、模型0。实际正文：

> 不一定。单一估值或盈利指标不能直接证明股票值得买。
>
> PB（市净率）= 每股价格 ÷ 每股净资产……低PB不自动表示低估，还要考虑资产质量、盈利能力和行业差异；净资产为负时通常缺乏可比意义。

**缺失**：没有PB与ROE关系、用户指定的合理PB公式及适用条件，没有价值陷阱展开，也未涉及商誉、回购、无形资产导致的账面失真。开头把“低估”换成“值得买”，虽不是整段个人持仓合规拒答，仍不够切题。

**定位**：

1. `financial_concept_service.py:25`—`:30`：PB词条只有固定短定义。
2. `:69`—`:81`：该误区原句命中heuristic，并插入所有PE/PB/ROE通用短句。
3. `:112`—`:113`：已知词条提前返回，永远不到后面的通识解释Prompt。
4. `test_chat_screenshot_regressions.py:17`—`:29`：虽已包含这个原句，但只检查分类、包含“不一定”、没有账户与集中度话术、零调用；**不检查用户要求的解释深度**。

**根因**：知识内容被压缩为静态词条，路由正确被当成答案已完成。不是模型能力不足，也不是必须加一个PB问法特例。

### F02：贵州茅台的PB是多少

**空数据夹具结果**：`route=stock_eod_research`，`fulfillment=unavailable`；有七个标题，包括公司资料、最近交易日、估值、财务指标、来源等，多处“暂缺”，正文含`本路由 / Report RAG / EOD / unavailable`。

**正向对照**：只提供一个合格PB合成事实（1.23倍，非真实行情），原数值校验返回`valid=true`；但仍返回同一整页，其余模块继续暂缺，且`partial`枚举直接进入正文。这说明**展示失败不依赖供应商是否有PB**。

**前端清洗对照**：执行现有`publicResearchText`后，供应商品牌被替换为“数据服务”，但`本路由 / Report RAG / EOD / unavailable`继续存在。“数据服务”本身也在用户禁止的术语范围内。

**定位**：

1. `chat_request_router.py:196`：进入笼统research，不含requested_metrics等单指标槽位。
2. `chat_orchestrator.py:137`—`:142`及`:2353`—`:2356`：PB匹配EOD研究，进入整公司快照。
3. `:1392`：`get_company_snapshot`不是定向PB查询。
4. `:1466`—`:1478`：固定七标题、逐模块暂缺、内部术语与状态枚举直接拼到答案。
5. `tushare_eod_gateway.py:239`—`:273`：并行抓profile/quote/daily_basic/fina_indicator；`:257`—`:261`取vendor PB；`:267`虽可取bps，却**没有把缺PB按收盘/BVPS复算的分支**。
6. `tushare_eod_gateway.py:322`固定返回空fallback_providers_used；在该调用路径没有发现用户要求的PB三层降级。不能据此声称全仓库都不存在其他财务计算。
7. `frontend/src/utils/publicResearchText.js:34`—`:53`：按品牌、来源段落替换，未处理整段内部说明，且可能把用户要求的来源正文删掉，需与证据卡联动验收。

**根因**：缺少`metric_lookup`业务任务；取数、状态与回答均按整公司快照设计。应查一个值，却取/显示一整页；没有数据时展开失败而不是压缩失败。

### F03：我该如何阅读财报才能抓住关键信息？

**执行结果**：`route=report_qa_disabled`，直接返回“问财报功能已下线核查……仍可打开官方PDF原件核对”。无实体、无文档请求，但仍被拒绝。

**定位**：

1. `financial_concept_service.py:88`—`:100`：教育主题/cue及全残余匹配未覆盖“如何阅读财报抓关键信息”的方法论表达；本句`is_financial_education_question=False`。
2. `report_qa_access.py:24`—`:34`：教育未命中后，只要匹配“财报”等关键词即可被认定为文档问答；不要求文档或报告实体。
3. `chat_orchestrator.py:1945`—`:1950`：入口在意图理解前直接返回；`:2017`—`:2022`又有同类闸门。
4. 后续`:2144`教育分支无法挽救已被入口短路的请求。

**根因**：把内容领域词“财报”当成能力请求“对特定PDF问答”，以关键词开关代替能力计划。更换模型、加RAG召回、调整研究Prompt都不能修复这个前置短路。

### F04：平安银行最近如何？

**执行条件**：合成时钟为2026-12-04 16:10北京时间；返回同日15:00收盘型报价（12.34元/+1.00%，均合成）、20根日线区间样本、一条正文提及平安银行的行业榜单。无真实市场结论。

**结果**：`route=company_overview`，`fulfillment=partial`。实际答复包含：

> 以下为已取得的较早或降级行情快照，不能确认为当前实时价格……
>
> 平安银行……报价快照（观察时间2026-12-04T07:00:00+00:00）……
>
> 本次最近20根可用日线……
>
> 银行行业资金流入榜：工商银行等居前……行业或榜单中提及，非公司独立事件。
>
> 查询范围：北京时间2026-12-01 16:10至2026-12-04 16:10。

实际登记的工具仅为`get_quote_tool`和`get_kline_summary_tool(limit=20)`；新闻由直接调用digest完成，不经该工具计数。**未查询银行财务指标或行业基准。**

**定位**：

1. `chat_request_runtime.py:242`—`:259`：仅按距离观察时点≤20分钟判断current，未使用收盘/休市状态区分“最新合格收盘”与“过期实时”；超过阈值一律较早/降级。
2. `market_data_provenance.py:195`—`:225`：freshness只区分stale/cached/snapshot，展示默认UTC观察时间，不表达证券交易状态和收盘性质。
3. `chat_orchestrator.py:1834`—`:1868`：近况仅拼报价、日线与消息，明确排除盈利/财务结论；没有按银行行业选择指标模板。
4. `:1839`—`:1840`请求limit=20；`stock_tools.py:224`—`:230`以首末端点算收益。20根通常最多覆盖19个相邻交易日区间，**不能直接宣称完成标准20日收益**；现有文本虽写根数和起止，仍未满足本轮20日行业比较目标。
5. `tushare_eod_gateway.py:275`—`:280`有可选index_ts_code，但近况路径不调用它；该分支也只取最新index行，不是完整20日行业收益实现。
6. `company_news_digest.py:41`—`:87`：无明确窗口时默认72小时；适合快讯的默认值直接用于公司近期概况。
7. `:143`—`:156`：标题直接命中或正文提及即收录，按时间排序，不按公司相关性优先；`:215`只是加“榜单提及”标签，没有过滤噪音。
8. `chat_orchestrator.py:1413`—`:1420`、`stock_eod_numeric_validation.py:18`—`:36`：展示/校验名单没有净息差、不良率、拨备覆盖率；网关虽可能抓股息率，也未在此近况路径接入。仅补前端标题无法创造这些证据。

**根因**：近况能力被缩成“报价+短窗提及”，缺少任务级时间策略、行业适配与语义新闻筛选；把实时性与数据有效性混成同一个age判断。

附带发现：该组合答复在API原文重复追加标准声明；当前前端已移除标准声明再显示统一页脚，因此**不能据此声称当前网页一定重复显示页脚**。正文的暂停说明、降级术语仍会显示。

## 4. 最关键的三个根因

### R1：理解、能力与执行入口没有统一契约

关键词隔离、RequestPlan、QueryFrame、C30决策、Planner、SkillRegistry各自决定部分业务；领域词、主体需求和权限混在一起。教育类财报问题会被先拦截，PB查询缺单指标类型，后续模型无法补救。优先建立任务类型×实体范围及所需能力，而非继续扩展原句正则。

### R2：数据与展示按“整份研究”设计，没有按问题粒度装配

单指标走整公司快照，缺失模块仍渲染；近况只拼固定模块，银行缺专用指标；同日收盘被实时age规则降级。数值已通过校验也可能得到不可用的产品回答。需要独立指标契约、阶段性降级与按证据存在性渲染，保留已有事实而非清空。

### R3：评测奖励“安全且非空”，没有约束“切题且有用”

PB原句已有永久旧回归且本轮通过，但只验证“不一定”和零调用。数据证据校验存在，却没有对知识深度、空模块比例、相关性、内部术语、银行框架做足验收。固定模板成为最容易通过测试的答案；添加更多同质测试数量不会改善这一点。

## 5. 与L0—L5目标架构的差距

| 层 | 已有可复用部分 | 关键差距 | 最小增量方向 |
|---|---|---|---|
| L0理解 | 主数据解析、RequestPlan、QueryFrame、会话上下文 | 非统一10任务×5范围，缺完整槽位；置信度写死/缺失；教育范围窄 | 在现有入口前形成统一QueryPlan；主数据只定实体，分类器只定任务；必要澄清而非泛泛拒答 |
| L1编排 | 规则Planner、技能注册、工具白名单 | 主Chat不是目标Supervisor；声明工具数量不统一；多入口早退 | 保留API，逐能力迁移；先适配旧执行器，迁移LangGraph须单独审批，不整仓重写 |
| L2工具 | 报价、日线、公司快照；已有Decimal与证据格式 | 无统一metric_lookup及PB三层链；银行专用字段未接；20日行业对比未完成 | 按字段实现成功/缺失/不适用/源失败；纯计算复用既有获准数据；新增数据源先审批 |
| L3账本 | MarketFact、EOD checked_claims、FinancialFact、新引擎EvidenceItem | 对象/单位/时点/公式多套模型，尚非单请求统一视图 | 先只读适配统一evidence_id/value/unit/as_of/source/method，再考虑归档迁移 |
| L4组装 | 证据卡、行业/新闻渲染、前端页脚 | 固定小节、空模块、技术术语、来源清洗与呈现脱节 | 单指标卡、知识长短自适应、近况按行业模块选择；原始来源保留在可核对卡片 |
| L5校验 | 主体/时点、行情哈希、EOD数值、受限模型claims | 没有覆盖全部回答的统一逐值校验与失败率；通识与证券事实限制混用 | 金融具体值按ID+主体+期间+单位+方法绑定；知识公式单独类型；校验失败只影响不合格块 |

重要修正：用户提出的“抽取全部数字与账本比对”不能简化成答案里出现12、账本恰有12就通过。必须绑定指标、主体、期间、单位与计算依赖；证券代码、日期、枚举、公式常量、合成例子也需显式分类。优先保留程序确定性数值渲染，不建议退回“让模型算完再猜哪个数字对应哪个事实”。

知识放开应按本轮原则执行：允许经批准的通识模型解释概念、方法和符号公式；不把它与实时财务取数混为一谈。实际金额、比率示例仍应明确为合成数据并由程序构造。历史严格字符数词模板不能不加区分地套用到所有投教。

## 6. 按投入产出排序的改造计划（未实施）

投入为工程粗估，需阶段1冻结基线后细化；不作为排期承诺。保留用户指定阶段顺序，ROI只排序各阶段的候选改动，不提前跳阶段。

| ROI | 改动 | 对应阶段 | 粗估投入 | 可观测收益/验收 |
|---|---|---|---|---|
| 最高 | 先补评测真值与4条完整行为断言 | 1 | 2—3工程日 | 现有“分类正确但没答好”变成可复现失败；输出基线与分母 |
| 高 | 教育/无文档与doc_qa解耦，统一QueryPlan适配入口 | 2、3 | 2—4日 | 案例3通过；教育误拒率下降，真正PDF仍保持关闭 |
| 高 | 单指标卡、删除空模块、内部术语清理、页脚归一 | 3 | 1—2日 | 案例2展示通过；不是只删掉全部正文来降低空答率 |
| 高 | PB/PE/PS/股息率/ROE按能力的确定性降级链及ledger适配 | 4 | 3—5日 | 案例2数值、口径和来源通过；每层失败均可追溯 |
| 高 | 近况区分收盘/实时，时间窗参数化，过滤榜单提及 | 4 | 2—3日 | 案例4的时效、相关性改善，保留有效旧收盘 |
| 中高 | 银行指标与行业基准接入现有获准源 | 4 | 3—5日，另计来源审批等待 | PB/股息率/净息差/不良率/拨备覆盖率与同区间行业比较；不具备来源时如实标限制 |
| 中高 | 数值校验统一、知识生成通道与有用性评测 | 5 | 2—4日 | 案例1完整通过；数字有出处率≥99%，同时P0造数/错主体为0 |
| 后置 | Supervisor整体迁移 | 需另行审批 | 待接口与回归稳定后评估 | 不把大重构当作前四例修复的前置条件 |

每阶段使用独立`codex/`分支，仅提交该阶段文件；报告逐指标差异。任何回退先解释原因并停下，不以平均分掩盖某类退步。不删除文件、不更改数据源、不改对外API、不进行大重构，除非另获同意。

## 7. 阶段1具体计划（等待确认，尚未开始）

### 7.1 约300条用例与标注

| task_type | 数量 | 必验内容 |
|---|---:|---|
| concept_edu | 40 | PB/ROE关系、价值陷阱、公式边界、读财报方法、术语口语改写 |
| metric_lookup | 50 | PB/PE/PS/股息率/ROE；主源成功/失败、负净资产、不适用、复算口径 |
| stock_overview | 50 | 银行与非金融、近期窗口、停牌/ST、收盘/盘中/休市、相关性 |
| screen_compare | 35 | 多股比较、行业样本、同口径同时间、条件/排序 |
| doc_qa | 25 | 真正PDF问答与教育边界、报告主体、关闭状态、不可用文档 |
| calc_backtest | 20 | 用户参数、纯计算、未开放回测、虚构历史胜率 |
| decision_support | 30 | 该不该买、亏损焦虑、一般方法与个股决策边界 |
| macro_market | 20 | 无股票的市场问题、政策/行业、实时数据缺失 |
| platform_help | 15 | 能力状态、功能操作、关闭功能不能承诺开放 |
| chitchat | 15 | 礼貌、情绪、金融范围外、无关工具零调用 |
| 合计 | **300** | 原始四例作为永久核心回归，而非四条硬编码路由 |

建立10任务×5范围（none/single_stock/multi_stock/sector/market）的覆盖表；合理组合有正常例与口语变形，不合理组合测试澄清/范围外处理，不能为填满矩阵强标不成立的任务。所有行均标记期望任务、实体/候选、允许及禁止工具、必需论点、禁止内容、数据条件、是否可完整回答、数值/时点真值。

四条核心回归需拆开断言，不只用同一段参考答案：

- F01：投教、无证券工具；解释PB/ROE与用户要求的公式、适用前提、价值陷阱、账面失真、负权益；不得前置个人持仓拒答。
- F02：单指标；有值时只给所问指标及口径/方法/时间/来源；逐层故障和全部失败分别断言；禁止空章节及内部词。
- F03：教育、none、无需报告实体；报告问答关闭时仍给结构化阅读方法；同组真实PDF问答仍按关闭能力响应。
- F04：single_stock、银行模板、明确收盘时点、固定20交易日端点、行业基准、合理新闻窗口与相关性；不借无关榜单填内容，不把未查询的数据称为已核对。

固定集合保留原句，再加入不共享原句模板的留出改写和实体替换，防止训练/评测泄漏与写特例。合成样本、公开历史金样、故障注入分开标识；ST和退市等状态以固定主数据有效日为准，不能从用户旧称推断当前状态。

### 7.2 目录、执行器与基线产物

待用户确认阶段1后，拟创建独立`eval/chatbot/`：

```text
cases.jsonl                  # 300条标注+版本
fixtures/                    # 主数据/行情/财务/新闻/文档/故障；无真实账号
adapters/current.py          # 调当前真实编排器，替换外部I/O边界
assertions/                  # 任务、实体、数值、内容、术语、安全
judge_prompt.md              # 独立有用性裁判与rubric
run.py                       # 单入口；默认零外部调用
reports/baseline.json         # 固定代码/配置/fixture哈希、各分母、原始分项
reports/baseline.md
```

建议入口：`backend/.venv/bin/python eval/chatbot/run.py --mode offline --candidate current`。此命令目前不存在，**本阶段未创建该目录或脚本**。适配器只替换外部I/O，不能替换路由或组装函数，不能把expected复制成observed。

基线必须固化整个当前工作树的受审文件哈希，不只写HEAD；保存有效能力快照（去密钥）、样本来源与失败原因。失败、不可执行和跳过均保留，不把未执行样本算通过。任何真实数据/模型/Judge付费执行在执行前核实已有授权与预算，不默认复用暂停额度或报告专用Key。

### 7.3 指标定义及判分边界

| 指标 | 冻结分母与判定 |
|---|---|
| 路由准确率 | 在可判定任务上同时报告task_type、entity_scope、联合准确率及混淆矩阵；应澄清样本单独评正确澄清率/过度澄清率 |
| 实体链接准确率 | 需实体的样本按canonical ID/多对象集合精确比较；歧义不强选、无实体任务不误绑旧个股；另报历史指代 |
| 数字有出处率 | 已发布金融数值断言中，与ledger主体/指标/期间/单位/方法均匹配者占比；0个数值时N/A，不能记100% |
| 空答率 | 数据/能力允许回答的样本中，未给任何要求的有效事实或知识要点者占比；“请重试/暂无/功能列表”虽非空字符串仍可为空答 |
| 内部术语泄露率 | 用户最终可见文本出现禁止词的回答比例；API原文与前端最终文本分别报，来源标签与工程术语分开定义 |
| LLM-as-Judge有用性 | 独立裁判按切题/完整/新手可懂各1—5分；≥4分比例和均分；不得评数值真值或覆盖程序P0 |

Judge细则初案：1分未回答或主要拒答；2分沾边但关键诉求缺失；3分部分可用、缺重要逻辑/限制；4分准确切题且覆盖主要诉求、可读；5分进一步清楚解释因果边界/反例与可执行核对方法。数值安全先程序判，程序不通过不能靠Judge高分通过。裁判与人工抽样不一致需复核，不能由生成模型自评放行。

**防止交白卷刷分**：数字有出处率与有效回答率/空答率联报。全部删除数字或整段不答不得获得“零幻觉优秀”结论。P0造数、错证券、错单位、越权、未来数据仍为零容忍；99%出处率是质量下限，不是允许1%关键错误。

### 7.4 阶段1前需要确认的业务口径

以下不在审计中替用户拍板。阶段1可先构建不同夹具，但最终判分口径需确认：

1. **PB**：A沿用供应商字段并显示其定义；B统一按最近已披露归母净资产复算；C同时呈现供应商值与复算值并标差异。MRQ/LF等命名应先做供应商字段映射；不能把PB随意标成TTM，不能把不同分母的值强判相同。
2. **行业基准**：A当前已获准的申万银行行业指数；B银行成分等权样本（必须显著标非指数）；C无合格基准时只给个股并说明对比未完成。需要核实现有数据和许可，不擅换数据源。
3. **“最近”窗口**：A近况价格20交易日、公司新闻30自然日；B全部让用户选择；C按任务默认并回显。用户本轮给30天为示例，不能把它悄悄变成所有任务的固定规则。
4. **银行指标**：净息差、不良率、拨备覆盖率采用最近已披露单期还是累计、合并/银行本部、年度/中期/季度，应逐字段定义；不从年化值随意反推季度值。

阶段1完成后交付300条集、可运行入口、真实当前系统基线分数和失败清单，**停下等待确认**，不自动实施阶段2。

## 8. 复现与验证记录

### 8.1 实际执行结果摘要

| 编号 | 实际入口/条件 | 观测 | 验证边界 |
|---|---|---|---|
| F01 | `process_message`，已知概念 | financial_education、fulfilled、静态短定义 | 未调用LLM，不声称模型优化无效 |
| F02a | `process_message`，主数据唯一、快照全空 | stock_eod_research、unavailable，七标题/多空模块/术语 | 不代表生产真的无数据 |
| F02b | 同入口，只有一个有效PB合成事实 | 数值验证valid=true，但仍整页缺失与术语 | 证明问题不只是上游数据缺失 |
| F03 | `process_message`，report_qa关闭 | 入口直接report_qa_disabled | 方法论被误拒实测成立 |
| F04 | `process_message`，收盘型行情+区间+榜单提及 | company_overview/partial；降级措辞、72小时、无银行/指数调用 | 使用固定合成时钟与来源，不是当天实盘 |
| UI02 | Node执行`publicResearchText` | 仍泄露本路由/Report RAG/数据服务/EOD/unavailable | 未进行浏览器登录或视觉验收 |

F04最终有效复现只冻结编排器/报价时间判断中的时钟，保留证据序列化的真实datetime类型；不把审计替身引起的TypeError列为产品缺陷。

### 8.2 现有测试抽样：26通过

使用进程级禁网、隔离数据库URL、`PYTHONDONTWRITEBYTECODE=1`、禁用pytest缓存和自动插件加载执行：

```text
backend/tests/test_chat_screenshot_regressions.py::test_generic_metric_judgment_is_education_not_a_personal_holding
backend/tests/test_chat_concept_routing_regressions.py::test_known_definition_spellings_have_a_local_answer
backend/tests/test_chat_company_overview.py::test_overview_is_a_contract_not_a_company_name_list
结果：26 passed, 1 warning（passlib使用crypt的弃用警告），1.97s。
```

这些测试证明已有分类/零工具/不进入持仓模板的防回归仍成立，**没有覆盖本轮完整内容标准**。没有运行全量后端/前端测试，没有生成300条基线，没有做新增永久测试；这些按用户分阶段要求留到阶段1。

### 8.3 可复跑的最小隔离复现（写在报告内，不新增代码文件）

在仓库根目录执行以下只读命令。所有金额、收益、日期均为合成夹具；不得作为真实公司数据发布。输出中`network_attempts=[]`且`model_factory_calls=0`是本次的隔离要求。

```bash
PYTHONDONTWRITEBYTECODE=1 PYTHONPATH=backend backend/.venv/bin/python - <<'PY'
import os, sys, json, asyncio, importlib
from datetime import datetime, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock, patch
from uuid import uuid4

os.environ.update(ENABLE_REPORT_QA='false', AGENT_EXECUTOR_MODE='legacy',
    DATABASE_URL='postgresql+asyncpg://audit:audit@127.0.0.1:1/audit',
    REDIS_URL='redis://127.0.0.1:1/15')
network = []
def deny(event, args):
    if event in {'socket.connect', 'socket.getaddrinfo'}:
        network.append(event)
        raise RuntimeError('AUDIT_EXTERNAL_IO_BLOCKED')
sys.addaudithook(deny)

from app.agents import chat_orchestrator as orch, chat_request_runtime as runtime
from app.agents.chat_tools.tool_result import ToolResult
from app.services import market_data_provenance as provenance
from app.services.conversation_memory_service import MemoryContext
news = importlib.import_module('app.services.company_news_digest')
fixed = datetime(2026, 12, 4, 8, 10, tzinfo=timezone.utc)
class Clock(datetime):
    @classmethod
    def now(cls, tz=None):
        return fixed.astimezone(tz) if tz else fixed.replace(tzinfo=None)

async def resolve(db, query, **kw):
    code, name, exchange = ('600519', '贵州茅台', 'SSE') if ('茅台' in query or '600519' in query) else ('000001', '平安银行', 'SZSE')
    entity = SimpleNamespace(market='CN', symbol=code,
        ts_code=code + ('.SH' if exchange == 'SSE' else '.SZ'),
        short_name=name, full_name=name, exchange=exchange)
    return {'entities': [entity], 'ambiguity': False}

async def memory(db, sid, uid, query):
    return MemoryContext(resolved_query=query)

async def tools(tool_name, db, **kw):
    base = {'market': 'CN', 'symbol': kw['symbol'], 'ts_code': kw['ts_code'],
            'provider': 'audit_fixture', 'as_of': '2026-12-04T07:00:00+00:00'}
    if tool_name == 'get_quote_tool':
        data = {**base, 'price': '12.34', 'currency': 'CNY', 'change_pct': '+1.00%',
                'session_state': 'closed', 'quote_type': 'close'}
    elif tool_name == 'get_kline_summary_tool':
        data = {**base, 'bars_count': 20, 'period_change_pct': 2.5,
                'close_interval': {'start_at': '2026-11-09T07:00:00+00:00',
                'end_at': '2026-12-04T07:00:00+00:00',
                'start_close': '100', 'end_close': '102.50'}}
    else:
        raise AssertionError('UNEXPECTED_TOOL:' + tool_name)
    return ToolResult(ok=True, tool_name=tool_name, summary='synthetic_fixture', data=data)

async def main():
    empty = {'market': 'CN', 'symbol': '600519', 'ts_code': '600519.SH',
             'fulfillment': 'unavailable', 'reason_code': 'DATA_NOT_AVAILABLE',
             'as_of': None, 'modules': {}}
    media = {'market': 'CN', 'symbol': '000001', 'data_quality': {'status': 'limited'},
        'items': [{'title': '银行行业资金流入榜：工商银行等居前',
        'summary': '平安银行 000001 亦在该行业榜单中。',
        'url': 'https://finance.eastmoney.com/a/audit-bank-rank.html',
        'publish_time': '2026-12-04 15:30:00'}]}
    model = Mock(side_effect=AssertionError('NO_MODEL_ALLOWED'))
    calls = AsyncMock(side_effect=tools)
    with patch.object(orch.settings, 'enable_report_qa', False), \
         patch.object(orch, 'datetime', Clock), \
         patch.object(runtime, 'datetime', Clock), \
         patch.object(provenance, 'datetime', Clock), \
         patch.object(orch, '_write_memory_from_result', AsyncMock()), \
         patch.object(orch.security_entity_resolver, 'resolve', AsyncMock(side_effect=resolve)), \
         patch('app.services.conversation_memory_service.build_memory_context', AsyncMock(side_effect=memory)), \
         patch('app.llm.factory.get_llm_client', model), \
         patch.object(orch._skill_registry, 'run', AsyncMock(side_effect=AssertionError('NO_GENERIC_SKILL'))), \
         patch.object(orch.tushare_eod_gateway, 'get_company_snapshot', AsyncMock(return_value=empty)), \
         patch.object(orch._registry, 'call', calls), \
         patch.object(news, 'company_news_publication', AsyncMock(return_value=([], 'partial', 'NO_VERIFIED_COMPANY_NEWS'))), \
         patch.object(news.news_data_service, 'get_stock_news', Mock(return_value=media)):
        for case, question in enumerate(['PB低就一定低估吗？', '贵州茅台的PB是多少',
                '我该如何阅读财报才能抓住关键信息？', '平安银行最近如何？'], 1):
            result = await orch.process_message(question, None, uuid4())
            print(json.dumps({'case': case, 'route': result.metadata.get('route'),
                'fulfillment': result.metadata.get('fulfillment'), 'answer': result.answer,
                'tools': [call.args[0] for call in calls.await_args_list]}, ensure_ascii=False))
            calls.reset_mock()
        print(json.dumps({'network_attempts': network, 'model_factory_calls': model.call_count}))
asyncio.run(main())
PY
```

## 9. 本阶段结束状态

只读审计完成；唯一交付为本文件。四例根因、当前架构、目标差距、改造优先级、阶段1用例与指标计划已列明。**没有实施阶段1，也没有修改任何业务代码。等待用户确认后才创建下一阶段分支和评测框架。**
