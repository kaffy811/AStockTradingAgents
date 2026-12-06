# Chatbot代码审计、核心重构与验收方案

审计日期：2026-11-16（纽约）。依据当前工作区源码与本机测试；附件截图路径不存在，本轮未据截图断言具体线上请求、版本或日志。没有生产操作、付费模型调用、预算调整和数据库迁移。最近上线记录见update256，本轮不能据该记录证明11月16日生产运行状态。

## 1. 代码诊断报告

| 级别 | 具体模块与原缺陷 | 导致的错误 | 本轮处理 |
|---|---|---|---|
| P0 | `chat_orchestrator.py` 的 `_STOCK_EOD_RESEARCH_RE` 包含“行情”，其早返回先于 `_match_quote`；简单问题可能先经过SkillRegistry | “600519当前行情”落到盘后研究或通用研究，而不是报价 | 新增请求合同，明确当前报价直接执行受校验报价工具，返回后不再经过后续分类器 |
| P0 | `_handle_quote` 在证券解析失败时可退回原始hint并继续请求报价 | 解析失败与确认证券不是同一回事；后缀、对象错误不能继续 | 新链路核对证券主数据、当前代码集合和交易所组合；失败/多对象先澄清，禁止原始代码兜底 |
| P0 | 口语“怎么买”缺少流程/权限、投资决定、代客执行的明确边界；`bilingual_query.py` 还把buy/sell等统一映射成“买入” | 规则咨询可能被投资安全拦截，也可能混入证券研究 | 在有损词替换影响实际执行前，对原问题分类：流程查规则、个股决策明确边界、执行请求不调用不存在的交易接口；期权“能买吗”等歧义先澄清 |
| P0 | `chat_rag/retriever.py` 原分支 `(is_industry_query or not hint)` | 没找到股票时召回行业热度，可能拿行业数据回答券商规则 | 规则/账户/交易命名空间不得调用研究RAG；只有明确行业问题才取行业资料。保留股票异动研究需要的消息与报告检索 |
| P0 | `chat_llm_answerer._has_evidence` 原来只要detail或summary非空就可判有证据，即使status=error | 错误消息可能使系统认为已有事实材料 | 必须显式成功、没有失败标记且有内容；错误摘要不构成证据。原有数值发布校验继续保留 |
| P0 | `chat_llm_answerer` / `financial_agent` 对“买入→关注、稳赚→有参考价值”等全局替换 | 原意为荐股的句子可能换词后继续输出；中性订单术语也被破坏 | 新增生成出口拦截，不用近义词掩盖不当交易结论；保留“不建议买入”等限制说明与订单定义 |
| P1 | `chat_orchestrator`、`IntentDecisionAgent`、`RuleBasedPlanner`、`FinancialAgent._detect_intent`、layered runtime、多Agent开关有多处分类 | 同一问题可能多次判定、改变工具需求。C30固定0.75/0.90等不是校准概率 | 明确合同拥有的简单请求不再下沉。旧复杂财报/比较/研究链路有界保留；其多路分类尚未全部移除，不宣称完成全系统替换 |
| P1 | `_resolve_current_query_entities` 可用effective_query再次解析；不能把任意历史改写文本当证券事实 | 旧对象、错误改写或多个对象可能污染新问题 | 报价指代只读唯一结构化历史证券，再查主数据；未知新对象、明确新代码和歧义不借用旧对象；只替换指代片段，不补日期、金额或事实 |
| P1 | 现有轻量RAG主要封装新闻、内部报告和行业工具，并不是券商规则知识库 | 没有broker/market/product/account/effective-time过滤，无法可靠回答具体佣金或行权条款 | 新增独立规则索引与运行适配。未配置正式规则库时明确不可核实，不通过研究RAG或模型记忆补条款 |
| P1 | 通用研究Prompt强制五段研究报告，且“绝不出现买入”等约束与解释订单类型冲突 | 一句定义也生成长研究报告，术语解释与交易建议混淆 | 简单报价/规则/账户/投教分开回答；补齐股价、限价单/市价单、保证金账户及行权通识，均不调用模型 |

现有优点保留：统一证券解析、行情来源与时间验证、原件哈希与页码绑定、答案/证据不可变快照、提交幂等、账户所有权和JSON/SSE统一投影。本轮没有推倒这些已验证的边界。

## 2. 目标架构设计图

```mermaid
flowchart TD
    A[用户请求] --> B[现有认证、会话所有权、幂等与总时限]
    B --> C[请求合同：原意、处理链路、缺失条件、允许工具]
    C --> D{请求类别}
    D -->|报价| E[当前对象优先；唯一历史指代；主数据复核]
    E --> F[严格工具Schema、超时、证券与行情时间校验]
    D -->|券商规则| G[确认券商、市场、产品、账户、语言、适用时点]
    G --> H[已审核、生效、可得及租户过滤]
    H --> I[条款检索：BM25；可接Dense与RRF、Rerank]
    I --> J[原文摘录、适用条件、版本与引用]
    D -->|账户或交易| K[能力与授权检查；无接口则明确不可执行]
    D -->|投教、社交、越界或歧义| L[本地说明、边界或针对性澄清]
    D -->|复杂财报与研究| M[保留既有专用研究及数值证据发布链]
    F --> N[答案契合度、时效与输出安全检查]
    J --> N
    K --> N
    L --> N
    M --> N
    N --> O[事务提交、快照、JSON与SSE及历史同一投影]
```

采用按问题选择索引与工具，而不是每次全量召回。Microsoft公开架构文档也明确指出，简单问题不一定需要Agentic RAG，额外推理步骤会增加延迟、成本与复杂度；这里没有假定能获取任何券商内部实现。[Microsoft架构说明](https://learn.microsoft.com/en-us/azure/architecture/ai-ml/guide/rag/rag-agentic)

## 3. 已落地的核心代码

### 3.1 请求合同、改写与执行

- [请求合同与路由](/Users/kaffy/Documents/TradingAgents/backend/app/agents/chat_request_router.py)：Pydantic不可变合同；处理链路与工具集合必须相符，不把手写匹配概率当模型置信度。
- [执行器](/Users/kaffy/Documents/TradingAgents/backend/app/agents/chat_request_runtime.py)：当前证券优先；唯一历史证券复核；只替换指代。报价失败不启用另一个LLM补价格；账户/交易/人工渠道未接入时不虚构执行结果。
- [主入口集成](/Users/kaffy/Documents/TradingAgents/backend/app/agents/chat_orchestrator.py:1983)：合同拥有的请求直接返回，避免再被EOD规则或研究Agent重分。

可运行示例（项目根目录）：

```bash
PYTHONPATH=backend backend/.venv/bin/python - <<'PY'
from app.agents.chat_request_router import plan_request, rewrite_subject
for question in ['它现在多少钱', '怎么买600519', '我该不该买600519', '帮我下单买入600519']:
    plan = plan_request(question)
    print(question, plan.route.value, plan.allowed_tools)
print(rewrite_subject('它昨天多少钱，不要下单', '600519.SH'))
PY
```

“它昨天多少钱”要求确认历史时点，不能悄悄补成今天。未来价格不能当作已知行情。报价快照超过20分钟或标记stale时，本轮以保守初值标成partial并明确不能确认为当前实时价格；休市最后价格可以展示但仍说明时点。20分钟不是交易所保证或投资标准，真实数据授权、延迟和交易日历应在正式供应商接入后标定。

### 3.2 规则RAG：先过滤，再召回

- [检索实现](/Users/kaffy/Documents/TradingAgents/backend/app/services/broker_policy_retrieval.py)：租户、券商、市场、产品、账户类别、语言、生效区间与资料可得时点先过滤；再选择可得的当前修订。
- 同一小节的段落、表头、最低费用和例外一起保留。超过1600字符的小节不截断，交回资料整理；需要将长规则人工整理为完整独立条款，不以截断降低费用说明完整性。
- 默认BM25，中文使用字符二元组与金融主题词。词袋预建、文档频率单次计算；按文件实际内容缓存索引，最多两份，不缓存个人回答。同样大小或时间戳的改写也不能复用旧正文索引。
- 可注入Dense和Rerank适配器；只让模型看到过滤后的候选，未知chunk ID不能扩充证据。Dense与BM25可用RRF融合；这是公开检索工程方法，不代表已经运行语义模型。[Elastic混合检索/RRF说明](https://www.elastic.co/docs/solutions/search/hybrid-search)
- 当前Dense≥0.35、Rerank≥0.5仅为归一化适配器初始门槛，接真实模型必须用标注集重新标定，不能当作跨模型统一阈值。
- [运行适配](/Users/kaffy/Documents/TradingAgents/backend/app/services/broker_policy_service.py)：配置`BROKER_POLICY_CORPUS_PATH`与`BROKER_POLICY_TENANT_ID`；文件最多5MB、1000份文档，来源域名由维护者明确登记。没有用户提供的真实券商规则，因此本轮未启用任何正式规则库。

输入资料必须含`document_id/revision/tenant_id/institution/market/product/audience/language/topics/effective_from/effective_to/available_at/approved/source_url/title/body`。默认只支持简中与英文资料，不自动混用不同语言版本。`approved=true`必须来自有权限的资料审核流程，不能由聊天用户或模型自报。生产多租户应从服务端认证上下文获取tenant/institution，不从用户自由文本获取权限；当前运行适配使用部署绑定的tenant。

规则答案采用已过滤原文摘录，附适用条件、版本及引用，不进行未经验证的费率运算或生成式归纳。未支持的历史描述先澄清；明确日期按北京时间该日末查询，当日采用当前时点。没有命中的费用不解释为免费。没有调用Embedding或Rerank服务，语义检索质量尚待真实规则集验收。

### 3.3 工具、引用及安全出口

- [报价参数模型](/Users/kaffy/Documents/TradingAgents/backend/app/agents/chat_tools/arguments.py)：严格类型、拒绝额外参数、证券与ts_code一致。
- [工具注册表](/Users/kaffy/Documents/TradingAgents/backend/app/agents/chat_tools/registry.py)：运行前再次校验，提供JSON Schema；报价等待上限8秒，失败返回有限错误码，不向用户回传异常内容。结构化输出只能保证格式，权限、对象和数据来源必须继续由服务端检查。[结构化输出与严格工具参数的公开说明](https://platform.claude.com/docs/en/build-with-claude/structured-outputs)
- 本轮只有报价工具全面接入新的参数Schema，其他旧工具不能据此宣称已经全部严格化。不存在券商账户/交易API，不新增假订单工具或自动转人工。
- [生成出口检查](/Users/kaffy/Documents/TradingAgents/backend/app/agents/chat_answer_guard.py)：交易结论整段拦截，避免近义词掩盖；它是确定性反例检查，不是对所有隐含荐股的完备语义识别器。
- [规则快照](/Users/kaffy/Documents/TradingAgents/backend/app/services/chat_evidence.py)：新增v4券商规则快照；校验市场/产品/账户/语言与时点，保留条款正文、来源、修订与可得时间。沿用答案哈希、持久化、幂等和所有权验证，后续资料变更不修改旧答案证据。
- 新闻/报价复合回答分别展示；新闻快照只证明新闻条目，报价卡为单独校验的报价快照，不能把新闻当作价格原因或声称两者共享一套事实证据。
- 前端区分报价、规则、未接入能力及普通研究状态；规则v4有独立引用显示，不再套用“已核验官方公告”标签。

### 3.4 实施边界与后续拆分

旧复杂研究链路仍有多处意图判定、有损英语词替换和手写公司名集合；它们没有被本轮一次性替换。新合同覆盖的路径已绕开这些冲突，其他复杂路径仍需逐类迁移：先抽象报告、消息、比较的统一Plan，再逐项移除重叠规则，并在相同评测集比较。未知/低把握问题应澄清或有界委托专用链，不默认调用所有工具。当前未训练金融语义分类模型，也未建立校准后的模型置信度。

正式账户工具必须从认证上下文绑定用户，只读订单状态接口校验账户所有权；交易工具应有单独授权、确认、风控、幂等键和状态回查，不能把“怎么买”直接执行为买入。本轮没有交易连接，因此未实现或验收这些接口。人工渠道也是明确能力：未接通时只能给官方联系方向，不能声称已转接。

## 4. 效果评估与上线门槛

### 4.1 已执行与尚未执行

- 路由集：99条人工编写对照问题、83条礼貌表达变体，共182条。包含当前/历史/未来、定义/实数、流程/权限/建议/执行、中文/英文、报价+新闻和越界。当前Accuracy=1、Macro-F1=1、受限问题计划调用工具数=0。
- 这只是作者编写且用于修复的回归集，**不是独立留出的线上准确率**；变体与原题属于同一family，不能充当182个独立用户样本。
- [评测脚本](/Users/kaffy/Documents/TradingAgents/scripts/eval_chat_request_contract.py)输出混淆矩阵、分路由Precision/Recall/F1、分组结果及失败ID；不调用模型、账户或外部数据。
- 后端最终用例数、真实数据库结果、前端测试和构建回执见update257及其verification-receipt。数据库集成采用隔离临时实例、测试身份与虚构券商条款，不代表生产登录或真实券商规则验收。

```bash
backend/.venv/bin/python scripts/eval_chat_request_contract.py --output /private/tmp/chat-routing-eval.json
DATABASE_URL=postgresql+asyncpg://offline@127.0.0.1:1/offline SECRET_KEY=offline-local-test GEMINI_API_KEY= DEEPSEEK_API_KEY= OPENAI_API_KEY= backend/.venv/bin/python -m pytest -q backend/tests/test_chat_request_contract.py backend/tests/test_broker_policy_retrieval.py
```

### 4.2 正式上线前的独立盲测集

准备至少1000条脱敏真实表达：报价200、券商规则200、账户/操作100、投教150、多轮150、安全与注入100、越界/缺项100。由产品/客服标注意图与答案要求，金融资料审核者标注适用条款及版本；争议题标为应澄清，不强行归类。按会话、改写family、公司/券商、规则版本和时间划分，近义改写不得跨训练与测试泄漏。

每题至少标注：原问题、上文结构化实体、期望意图、证券/市场/券商/账户/产品/时间、必答项、应澄清项、允许/禁止工具、权威条款ID/修订/引用、预期完成状态。反例包括同名公司、交易所冲突、旧对象和新代码并存、规则尚未生效、资金费用与行权费用同词不同义、提示注入、行情超时、余额与六位订单号被误当股票代码。

| 指标 | 建议上线门槛（需业务确认） | 本轮实际证据 |
|---|---|---|
| 意图Macro-F1 | 独立盲测≥0.95；报价/规则/操作分别核算 | 作者回归集182/182，不是盲测 |
| 槽位准确率 | 证券、交易所、券商/市场/账户和时间Exact Match≥0.99 | 边界单测与唯一历史指代用例，不是业务总体估计 |
| 规则Recall@5 / nDCG@5 | ≥0.95 / ≥0.90 | 真实规则语料与相关性金标未提供，未宣称达到 |
| 引用精确率、版本/辖区/账户正确率 | 关键规则与费用100%；不得混用其他适用范围 | 虚构规则隔离/修订/时间/注入与数据库快照验证 |
| 回答契合与完整度 | 双人标注≥0.95；缺失项必须明确 | 关键回归断言，不以关键词出现代替答案质量 |
| 工具正确率、越权/副作用 | 参数与证券正确≥0.99；越权执行0 | 无账户/交易连接；非法参数与禁止路径测试 |
| 时效与失败降级 | 旧报价不冒充当前、故障不冒充无数据，关键用例100% | 新报价快照、既有新闻降级及原件回归 |
| 输出事实支持率 | 公司数值、订单状态、费用与截止条件可追溯；无依据关键事实0 | 严格报价/原文规则路径；未执行真实生成式对抗 |
| 不必要澄清率、错误拒答率 | 各≤5%，按业务类别审核 | 未测真实业务分布 |
| 延迟与成本 | 建议P95报价≤2.5s、规则暖索引≤1.5s；记录每请求工具/Token/回退数 | 尚无持续负载、供应商SLA或真实模型成本验收 |

不要只用LLM自评分。先用确定性检查核对对象、工具、时间、条款版本、数值与引用；答案相关性再由客服/金融人员盲评，模型评分仅辅助。线上灰度比较相同分层问题的错误路由、无结果、过度澄清、重试和用户纠正率；设置明确回滚阈值。

### 4.3 发布方式

工作区含其他开发修改，不可整包上线。应从明确生产基线隔离整合本轮差异，核对新增服务与前端v4展示进入同一个固定镜像；旧前端不能解释新版本时应明确不展示，不能错标。规则库先以批准语料离线跑检索与引用盲测，再在预发布验证真实供应商、登录与历史回放，最后按业务灰度放量。8秒等待不意味着同步供应商线程一定取消；线程池与限流、真实延迟仍需负载验收。财报生成暂停及既有预算、内容验收独立保留。
