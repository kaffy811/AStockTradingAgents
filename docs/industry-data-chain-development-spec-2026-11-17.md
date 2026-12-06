# 盘晓 A 股行业数据链路开发搭建技术文档

版本：1.0 · 编写基准：北京时间2026-11-17 · 用途：开发实施、运维部署及独立验收。

**交付目标：使“行业分类与成分→行情采集→质量核验→版本发布→聊天读取→证据回读”形成可恢复、可复算的生产链路。** 优先完成收盘行业观察，后续再扩展盘中数据和事件解读。

本文依据本机现有代码及[update269](/Users/kaffy/Documents/TradingAgents/HKNA/update_report/update_269.md)编写。该记录中的线上版本为`chat-g23-d425e0a80144`，源码提交为`d425e0a80144f17f86c8e4321128b00936641938`。本文没有重新连接服务器确认实时状态，也没有执行采集、迁移、部署或模型调用。

文中的“现有”是已读代码或既有记录；“新增/建议/目标”是待开发设计。新增表、接口、参数和命令不得当成当前可用功能。本文中的示例数值、日期和UUID均为合成契约样例，不是市场数据。

## 1. 产品范围与交付边界

### 1.1 本轮必须达到的可用能力

| 用户需求 | 本轮交付行为 | 数据不足时行为 |
|---|---|---|
| 今天哪些行业值得关注 | 返回已发布收盘批次中的行业观察表，标明实际交易日、样本范围及排序依据 | 说明未取得当日/当前批次；若有允许展示的上一批次，显式标出日期 |
| 最近一次收盘哪些行业表现较强 | 同一交易日、同一分类层级的样本等权涨跌幅排序 | 不混入不同日期；不把旧数据称为今日表现 |
| 银行行业表现如何 | 返回该行业的样本涨跌幅、成交额、上涨家数、覆盖率 | 列出该行业缺失原因，保留其他有效行业 |
| 这些数据从哪里来 | 展示成员版本、报价批次、计算版本及发布时间 | 不以“程序运行成功”代替数据证据 |
| 刷新或打开历史对话 | 回读生成当时的答案与证据快照 | 不重新采集、不用新数据替换旧证据 |

首批范围固定为现有**9个申万一级行业**，分别为农林牧渔801010、基础化工801030、钢铁801040、有色金属801050、电子801080、食品饮料801120、医药生物801150、公用事业801160、银行801780。

现有`PILOT_INDUSTRIES`另外包含二级行业半导体801081；它不能作为第10个一级行业参与同榜排序。试点数据永远标注“已覆盖行业样本”，不能称为全市场行业排名。

### 1.2 后续独立扩展

- 全部一级行业：从有版本的分类目录加载目标集合，不能只把代码中的上限9改大。
- 盘中行业观察：独立数据源、快照时点、覆盖和时延验收；不得用收盘日线代替。
- 行业上涨原因、政策传导：单独检索可引用的事件证据，区分事实与解释；不得从价格上涨倒推出原因。
- 主力资金、北向资金等：成交额不等于净流入；未接相应合格数据时不展示这些结论。
- 财报问答、全文生成、付费模型仍关闭；行业链路不依赖它们开放。

## 2. 已有实现与具体缺口

| 模块/位置 | 现有能力 | 必须处理的缺口 |
|---|---|---|
| `backend/scripts/refresh_shared_daily.py:_collect` | 日历、10个试点成分请求、当日日线，事务写共享表 | 成分全失败也可能将批次置published；没有独立的行业发布门禁 |
| 同文件`run` | 北京时间16:00后、数据库咨询锁、3次尝试、10分钟间隔 | published为终态，同日普通重跑不能修复不合格行业；无显式历史重建模式 |
| `backend/app/models/shared_daily.py` | 日批次及逐证券报价 | `trade_date`唯一，无法保留同日修复版本；缺成员原始证据和独立发布版本 |
| `backend/app/services/shared_daily.py` | 规范化、覆盖清单、哈希、共享读取 | `0<len(rows)<6000`不能证明取全；行业覆盖依赖热股评分过滤结果 |
| `backend/app/services/industry_market_brief.py` | 完整输入哈希、来源/时点核验、L1等权样本汇总 | 请求时读取全部报价重算；只取最新published日；无效新批次可能遮挡旧可用批次 |
| 同文件`MarketScope/MarketRecord/validate_publication` | 严格公开契约 | v5限定最多9行业，扩展全部行业必须升级契约，不能静默改变旧证据解释 |
| `backend/app/services/chat_data_readiness.py` | 认证、只读、4秒超时，区分数据就绪与进程就绪 | 应明确目标交易日、批次、数据年龄、最近一次失败阶段；不可通过该接口补采 |
| `backend/app/agents/chat_tools/industry_tools.py:GetIndustryMarketTool` | 只读行业工具 | 应切为读取发布快照，不能读到半成品或在聊天中调用供应商 |
| `backend/app/services/chat_evidence.py` | 行业v5快照、答案与证据摘要校验、归属校验 | v2数据实现应映射到兼容v5输出；扩容时新增证据版本并保留v5解析 |
| `deployment/shared-daily-e1fc/` | 固定镜像、双层时间窗、锁、有限资源及回执 | 仅限11月17日三个时点；不是长期每日生产调度 |

**已确认的机制缺陷不等于已确认的供应商故障。** 权限拒绝、数据延迟、网络失败和本地校验失败，需要真实调用回执分别证明。不能因为结果为空就认定权限不足。

另一个口径问题必须单独修复：`industry_manifest()`通过`calculate_hot_scores()`排除ST等热股候选；`project_industry_market()`计算行业平均时又从原成员中取有效日线。这会使发布门禁和汇总使用不同样本。行业观察和热股筛选需要各自的明确样本策略。

## 3. 目标架构

沿用现有Python、FastAPI、SQLAlchemy、PostgreSQL、Docker、systemd。首版不增加Kafka、向量库或新的Agent框架。

```mermaid
flowchart TD
  TIMER[受控调度 / 明确批准的补采] --> JOB[固定镜像任务入口\n日期、版本、次数、请求预算、锁]
  JOB --> CAL[交易日历和目标交易日]
  CAL --> MEMBER[分类目录与成员版本]
  CAL --> QUOTE[同日未复权日线]
  MEMBER --> RAW[服务器私有原始归档与请求回执]
  QUOTE --> RAW
  RAW --> NORMAL[身份、日期、单位、完整性规范化]
  NORMAL --> DQ[行业质量门禁与确定性计算]
  DQ -->|不合格| REJECT[隔离结果 + 原因 + 有界重试]
  DQ -->|合格| PUB[不可变行业发布快照]
  PUB --> TX[短事务切换发布指针 + 审计事件]
  TX --> READ[共享只读发布读取服务]
  READ --> READY[认证 data-readiness]
  READ --> TOOL[get_industry_market_tool]
  TOOL --> ANSWER[确定性表格与任务状态]
  ANSWER --> SNAP[答案和证据快照同事务保存]
  SNAP --> REPLAY[归属校验、摘要校验、历史回读]
```

职责约定：

- 数据任务拥有供应商调用和写入能力；聊天API没有补采能力。
- 数据库发布指针是权威；Redis若复用，只缓存确定版本的结果，失效后读数据库。
- 分类、成员、报价、计算、展示各自带版本；多个用户读取同一公共行业发布，不重复购买/采集数据。
- 发布快照保存原始引用及计算结果；模型不参与计算涨跌幅、覆盖率、排序或编写失败原因。

## 4. 数据源接入契约

### 4.1 本项目需要验证的接口

| 接口 | 目标 | 现有/新增 | 接入核验要点 |
|---|---|---|---|
| `trade_cal` | 交易日、前一交易日 | 现有 | 返回目标日期，校验exchange、日期、is_open；保存来源观察时间 |
| `index_classify` | 有版本的L1/L2目录 | 新增目录刷新 | 明确`level`和`src='SW2021'`，不依赖默认版本 |
| `index_member_all` | 具体行业成员 | 现有 | 行业层级、成员身份、生效区间、行数上限、完整性和账户权限 |
| `daily` | 同日OHLC、涨跌幅、成交量/额 | 现有 | 日期一致，单位固定，记录请求分片和原始摘要 |
| 证券主数据/停复牌来源 | 上市范围、代码映射、缺失原因 | 优先复用已有服务，必要时新增接入 | 单独验证可用性；不能靠代码前缀推断所有证券身份 |

官方分类接口支持指定SW2021，目录中的分类版本、层级和父级需要一起保存；本项目扩围时应使用该目录形成目标集合。[Tushare分类接口](https://tushare.pro/document/2?doc_id=181)

供应商成分接口文档列有单次2000行限制，并提供层级、代码、纳入/剔除日期等字段。实际账户是否能调用、是否返回完整结果，应由本项目的受控探测证明。[Tushare成分接口](https://tushare.pro/document/2?doc_id=335)

日线文档说明行情为未复权，停牌期间不提供记录，并列明价格/昨收、百分比、手和千元口径。实现应保存供应商`pre_close`含义，不使用上一条数据库收盘价替换它。[Tushare日线接口](https://tushare.pro/document/2?doc_id=27)

### 4.2 权限与来源探测

新增独立`provider_probe`流程，仅在受控窗口和请求预算内运行：日历一个已知交易日、一个L1成员、小范围日线。探测不创建公开发布，不调用模型，不打印令牌或完整请求体。

探测回执字段：`endpoint、sanitized_params、requested_at、completed_at、http_status、provider_code、row_count、fields、payload_sha256、error_category、release_id、image_id`。

错误分类必须至少包含：`permission_denied、credential_invalid、rate_limited、transport_timeout、provider_error、response_schema_invalid、empty_result、truncation_suspected`。尚无经过真实样本验证的错误码映射时归为`provider_error`，不要将全部`RuntimeError`解释成权限不足。

现有`fetch_tushare_rows()`保留HTTPS、不跳转、不信任代理环境变量的边界；新增结构校验应检查`code/data/fields/items`类型、字段重复和行宽。原始响应仅服务器私有留存，公开接口只输出稳定错误码。

### 4.3 完整性、拆分和限流

1. 日线返回6000行或成员返回2000行时，不能直接接受为完整结果；当前“小于上限”检查也不能证明完整。
2. 先确认当前接口实际支持的分页方式，不给供应商接口臆造`offset/limit`参数。无法证明分页行为时使用文档支持的查询维度拆分并核对全集。
3. 成分可按已核验L2/L3子目录拆分，保存分片清单，校验父子关系与合并去重。重复历史区间需按有效期判定，不能直接“保留第一条”。
4. 日线优先同日批量取得；确需分片时必须记录完整分片计划，并在预算允许下补足。禁止突然降级成每个用户、每只股票循环采集。
5. 总行数与证券主数据、上次成功日和目标成分集合做交叉核验；缺行按证券分类解释，不把缺失记录填成0涨幅。
6. 整个供应商账号共用速率限制和请求计数，不只限制单进程。429等限流不触发无界并发重试。

## 5. 时间、证券和样本口径

### 5.1 必须保存的时间字段

| 字段 | 含义 | 不能替代它的字段 |
|---|---|---|
| `trade_date` | 数据所属交易日 | 服务器抓取日期 |
| `observed_at/fetched_at` | 本系统实际观察/获取时间 | 供应商业务发生时间 |
| `source_published_at` | 来源明确提供的发布时间，可空 | 自行推测的收盘时点 |
| `validated_at` | 本系统质量核验完成时间 | 任务启动时间 |
| `available_at` | 实际正式发布对读者可用的时间 | 回填成历史交易日的时间 |
| `query_as_of` | 服务端当前查询截止时间 | 用户传入的未来时间 |

数据库时间使用带时区时间戳；日期判定和用户展示统一北京时间。交易日历决定上一交易日，不使用“自然日减1”推算。[交易日历字段参考](https://tushare.pro/document/2?doc_id=26)

建议新增`expected_eod_trade_date`：交易日16:00前指向上一已完成交易日，16:00后指向当日；16:00—采集完成之间明确显示等待当日收盘批次。非交易日指向最近已完成交易日。该字段不代表供应商已就绪。

历史查询必须同时满足`trade_date<=目标日`和`available_at<=当时查询截止时间`。今天补采的历史记录不能伪装成昨天已经知道的数据。

### 5.2 成员版本

- 身份以证券主数据和规范代码为准，不仅按60/00/8等前缀猜测；未知市场、后缀冲突、退市/代码迁移无法确认时隔离并给原因。
- 本轮成员集合采用目标交易日的有效成员；纳入、剔除的端点包含关系需要按供应商语义与样本确认，并写入`membership_policy_version`。
- `is_new=Y`只说明当前成员视图，不是历史时点可用性的证明。仅有当前成员时，不能宣称完成历史无前视回测；历史重建需有合格的成员历史与观察时间。
- 成员摘要应覆盖分类来源、层级、代码、证券标识、有效区间、策略版本；现有只哈希证券集合的摘要可保留作兼容字段，但不足以单独承担完整成员版本。
- 同一版本的L1成员不允许同一证券同时归属两个L1；L2成员归属父L1不能当成跨层重复错误。

### 5.3 行业统计与热股筛选分离

行业观察首版使用有效成员中的合格日线，保留风险警示证券的类别标签，不套用热股模块的ST剔除规则。停牌或缺失日线不编造报价，也不为凑覆盖率擅自移出分母。

热股榜如需排除ST/退市等，使用另一个命名策略、分母及证据范围；它的Top10和评分不能被用来计算整个行业的平均表现。

冻结指标定义：

```text
M = 目标日有效成分集合
V = M中证券/日期/单位/OHLC/涨跌幅一致性全部合格的日线集合
coverage = len(V) / len(M)               # 门禁使用未四舍五入的比例
sample_return_pct = sum(pct_chg_i) / len(V)
sample_amount_cny = sum(amount_thousand_i * 1000)
up_count = count(pct_chg_i > 0)
up_ratio = up_count / len(V)
```

当前覆盖阈值保留**90%**；例如89.96%即使展示成90.0%也不能通过。所有样本都必须来自同一日线输入版本。

`sample_return_pct`是成分样本等权收益，不是官方行业指数。首版排序继续采用“样本收益降序、成交额降序、行业代码升序”；不称为综合投资价值评分。后续新增活跃度或资金指标应创建新指标/排序版本。

## 6. 存储设计：保留旧表，新增可修复的v2数据域

### 6.1 选择原因

不要直接去掉旧`shared_daily_batches.trade_date`唯一约束后插入第二行：旧采集器按单日唯一批次读取，旧读取器只按日期排序，都会产生兼容问题。

推荐新增独立v2表与读取开关，复用现有规范化函数及证据服务；旧表、已保存聊天和回切镜像保持可读。首版允许汇总与成员清单使用受约束JSONB，先完成版本/恢复闭环，再按实际性能决定进一步拆表。

### 6.2 新表字段契约（待开发）

| 新表 | 关键字段/唯一性 | 用途 |
|---|---|---|
| `industry_collection_runs` | id、job_key、attempt_no、request_id、status、phase、lease/fencing_token、请求计数、错误分类、起止时间、镜像/源码/配置摘要 | 运行账本；同一幂等request_id不新建采集 |
| `industry_membership_versions` | id、target_trade_date、classification_version、policy_version、content_hash、observed_at、完整成员payload、raw_ref | 不可变成员集合；按摘要去重 |
| `industry_quote_batches` | id、trade_date、source、content_hash、units_version、fetched_at、raw_ref、security_master_version、校验摘要 | 不可变报价输入版本 |
| `industry_quote_rows` | 主键(batch_id,ts_code)、规范化OHLC/昨收/pct/vol/amount、row_hash | 同一输入版本下逐证券原值；不更新覆盖原行 |
| `industry_publications` | id、dataset_key、trade_date、revision、quote_batch_id、member_refs、metrics_payload、input_hash、output_hash、policy/calculation/schema版本、validated_at、sealed_at | 只在通过门禁后封存的不可变候选发布 |
| `industry_publication_heads` | 主键(environment,dataset_key,trade_date)、publication_id、generation | 当日正式读指针，支持比较后交换 |
| `industry_publication_events` | id、head_key、from/to publication、event_type、reason、actor、occurred_at | promote/revoke/rollback审计，不能只保留最终指针 |

约束要求：

- `industry_publications`唯一键为`(dataset_key,trade_date,revision)`；内容摘要另作去重键。生产/影子通过head的environment隔离，不复制或改写同一发布内容。
- 所有引用有外键；heads使用包含dataset_key及trade_date的组合约束，保证不能指向另一日或另一数据集的publication。
- `available_at>=validated_at>=输入观察完成时间`；时间由服务器真实生成，不接受普通用户指定。
- `available_at`取实际promote事件的`occurred_at`，不是候选封存时间；在head与event事务提交后才对正式读者可用。它是读取投影字段，不通过事后修改不可变publication来补写。影子候选没有正式available_at。
- `raw_ref`是服务器私有文件/对象引用，不出现在普通用户接口。原始供应商响应按使用协议留存，不在聊天中公开整个成分表或令牌。
- 已发布payload、原始输入和历史证据禁止普通UPDATE/DELETE；纠错通过新版本及审计事件实现。清理策略必须保留所有被证据引用的版本。
- 公共行业数据不含用户持仓；会话、消息和证据继续按现有用户归属隔离。

原始归档建议路径：`/opt/tradingagents/data/industry/<trade_date>/<run_id>/`，保存去敏请求清单、源响应、各层摘要、质量报告和运行回执。权威持久化后再引用路径；先落临时文件、原子改名，再写数据库引用，失败临时文件由独立清理任务处理。

### 6.3 哈希与复算

使用规范JSON序列化、固定字段排序、明确小数及单位策略；禁止NaN/Infinity。输入哈希覆盖报价、成员、分类、日历引用和策略版本；输出哈希覆盖排序后的汇总结果和展示口径。

计算建议使用Decimal保存和计算规范价格、百分比、金额，输出再按协议转换；不要依赖不同运行环境的浮点隐式序列化来判定是否同一发布。若从现有float实现迁移，必须升级计算/哈希版本，保留旧版解释。

## 7. 质量门禁与发布标准

以下G-DATA编号只代表数据门禁，不等于项目整体G1/G2/G3验收已通过。

### 7.1 按层核验

| 门禁 | 必须核对 | 不合格处理 |
|---|---|---|
| G-DATA-01 日历 | 日期、交易所、开闭市、来源观察时间 | 日历未知禁止采集发布；真实休市记market_closed |
| G-DATA-02 成员 | 版本、有效区间、行业层级、身份、完整性、L1无交叉 | 隔离受影响行业，列具体原因 |
| G-DATA-03 行情 | 身份、目标日期、字段类型、单位、有限数、OHLC关系、价格正值 | 隔离证券；绝不更换成另一天的数据 |
| G-DATA-04 数值一致性 | `(close/pre_close-1)*100`与源pct_chg对照；源change对照 | 超出经过样本验证的舍入容差则隔离；不得按板块涨跌停阈值一刀切 |
| G-DATA-05 供应商完整性 | 分片完结、未截断、成员缺口可解释、异常数量变化 | 标明truncation或missing，不用总行数正常代替 |
| G-DATA-06 覆盖 | 每个行业未舍入coverage>=0.90，分母不变 | 该行业不可发布，其他合格行业可保留 |
| G-DATA-07 复算 | 成员/报价哈希一致、汇总和排序可重算、时间不过界 | 整个候选发布隔离，不移动head |
| G-DATA-08 服务投影 | 同一候选的工具、公开校验器、证据构建都接受 | 任一失败不切正式指针 |

现有涨跌幅复算容差为0.03个百分点，先作为兼容基线回归；新增容差必须基于源精度和边界样本解释，不能为通过数据而临时放宽。

### 7.2 三种不同的“成功”

| 状态 | 判定 | 用户能看到什么 |
|---|---|---|
| 任务执行完成 | 有结束时间与运行回执 | 不能据此展示行业名单 |
| 数据可发布 | 至少1个合格L1、输入完整且投影通过 | 可展示明确限域的partial样本；不代表9行业验收完成 |
| 试点业务验收通过 | 9个目标L1均通过，真实聊天/回读/负载/两个交易日检查通过 | 可以声明9行业收盘观察可用，仍不能声明全市场/盘中可用 |

整体publication应包含`target_count、verified_count、failed_industries、coverage_by_industry、data_quality`。某行业失败不能只返回空数组且丢失原因；没有任何合格L1时不得创建正式行业publication或移动head。

### 7.3 失败原因枚举

建议稳定原因码：`CALENDAR_UNVERIFIED、MEMBERSHIP_SOURCE_UNAVAILABLE、MEMBERSHIP_TRUNCATED、MEMBERSHIP_EFFECTIVE_DATE_INVALID、MEMBERSHIP_L1_OVERLAP、QUOTE_DATE_MISMATCH、QUOTE_TRUNCATED、QUOTE_IDENTITY_INVALID、QUOTE_UNIT_INVALID、QUOTE_NUMERIC_INCONSISTENT、INDUSTRY_COVERAGE_INSUFFICIENT、NO_VERIFIED_L1、INPUT_HASH_MISMATCH、PUBLICATION_PROJECTION_INVALID`。

用户只收到概括原因；endpoint、供应商错误码和去敏参数保存在内部回执。模型不得自行生成枚举、改写任务状态或清除失败记录。

## 8. 运行状态机、幂等及修复

### 8.1 状态机

```mermaid
stateDiagram-v2
  [*] --> planned
  planned --> collecting
  collecting --> validating
  collecting --> retry_wait: 可重试来源错误且有剩余预算
  collecting --> market_closed: 合格日历确认休市
  validating --> quality_rejected: 无可发布行业
  validating --> ready: 数据和投影通过
  ready --> published: 短事务移动正式head
  retry_wait --> collecting: 到达next_retry_at
  retry_wait --> exhausted: 次数或窗口耗尽
  collecting --> failed: 不可重试错误
```

运行账本状态可以变化；已创建的publication payload保持不可变。进程退出、HTTP 200、批次有日线都不能自动推导published。

### 8.2 并发与超时

- 保留主机互斥，数据库再按`dataset_key+trade_date`保护不同服务器任务；咨询锁必须所有写入者共同遵守。
- 使用独立、固定连接持有session级咨询锁，并在finally显式解锁或确保连接真正关闭；不能把带锁连接直接归还普通连接池。现有NullPool边界要保留或以等价实现替代。
- 网络调用放在数据库业务事务之外。发布阶段使用短事务和head行锁/比较后交换，不在持行锁时等待供应商。
- 任务有`lease_expires_at+fencing_token`。超时进程的旧token不能发布；回收器只在确认租约与运行实例失效后标记失败，不把collecting无限留存。
- 不应在新任务里释放其他任务的锁。发布与取消之间，以数据库内同一版本检查决定赢家。

咨询锁的会话级与事务级生命周期不同，实施前按数据库实际版本核对行为。[PostgreSQL锁文档](https://www.postgresql.org/docs/current/explicit-locking.html#ADVISORY-LOCKS)

### 8.3 幂等键

`job_key=(dataset_key,trade_date,collection_policy_version)`；一次调用另带服务端生成/批准的`request_id`。同一个request_id重复投递返回原run，不新增调用。

同一输入与计算版本重试可以复用已校验输入。发现同日来源纠错或成员修复时创建新输入/发布revision，不对已有publication执行upsert覆盖。

### 8.4 已有“published但行业不可用”的处理

1. 保留原共享批次、输入哈希、回执和已存在聊天快照；不把state手工改回collecting，不删除它来重跑。
2. 在新固定候选中完成v2存储、收集/校验和读取；使用明确日期、范围、请求上限和截止时间的修复任务。
3. 可复用已验证且未发生来源修订的报价输入；重新验证成员集合，必要时创建新的报价版本。
4. 新revision通过全部门禁后，以比较后交换方式移动当日head；记录from/to及原因。
5. 新查询读取新版本；旧聊天继续回读原快照。若旧发布后来被撤销，可显示撤销标记，但不能改写原文。

历史补采CLI应与“当日收盘任务”分开。日期参数不是绕过时间窗的后门：它必须校验任务配置、授权日期范围及请求预算；没有合格历史成员时明确拒绝历史PIT声明。

## 9. 核心服务接口与执行骨架

以下为**待实现接口契约/伪代码**，不是当前可执行命令；函数体由开发按本文约束实现。

```python
async def collect_industry_inputs(spec: CollectionSpec) -> SealedInputs: ...
def validate_and_aggregate(inputs: SealedInputs, policy: QualityPolicy) -> CandidatePublication: ...
async def seal_candidate(candidate: CandidatePublication) -> Publication: ...
async def promote_publication(publication_id, expected_head_generation, fencing_token) -> Promotion: ...
async def read_publication(db, *, dataset_key, cutoff, expected_trade_date) -> IndustryResult: ...
```

执行顺序：

```text
检查固定镜像/源码/配置/开关 -> 检查日期与请求预算 -> 创建幂等run
  -> 取得主机锁、数据库咨询锁及fencing_token
  -> 核对日历
  -> 获取/复用有证据的成员版本及同日报价输入
  -> 原始归档、规范化、逐行业质量核验、确定性汇总
  -> 无有效L1：记录quality_rejected，保持head不变，退出非0
  -> 验证公开payload与证据可构建，封存publication
  -> 短事务：校验run未取消、token有效、head generation未变
             写head与审计event，提交
  -> 用正式读取服务回查同一publication_id和input_hash
  -> 写最终回执；释放锁；清理私有临时凭据
```

若“封存成功、promote前崩溃”，只会留下未被选择的候选；若“promote成功、写回执前崩溃”，以数据库event判定实际发布，重试先查幂等结果。不能因日志缺一行就重复请求供应商。

## 10. 聊天API、业务状态与证据兼容

### 10.1 复用现有入口

- 现有`GET /api/v1/chat/data-readiness`：保持认证和`private,no-store`；不得创建任务或供应商探测。
- 现有聊天发送入口：意图`industry_market`仅允许`get_industry_market_tool`，接到行业新闻或具体个股问题时不能混用行业涨幅模板。
- 现有证据回读：继续通过当前会话/消息归属检查、答案摘要和payload摘要检查。
- `TUSHARE_SHARED_DAILY_ENABLED`当前主要影响部分共享读取路径，不是所有行业入口的总开关；v2必须新增明确读路径开关，不能假设旧开关可以完整关闭行业v2。

新增配置建议：`INDUSTRY_PUBLICATION_READ_V2_ENABLED=false`控制API读路径，`INDUSTRY_COLLECTION_V2_ENABLED=false`控制数据任务，`INDUSTRY_DATASET_KEY=sw2021_l1_pilot_eod_v2`固定样本策略。读v2开启但无合格发布时返回缺失，不暗中换到另一套v1数字；数据回退需显式切读路径并记录配置版本。以上变量当前尚未实现。

### 10.2 readiness新增字段建议

兼容保留已有`status/reason_code/verified_sample_industries`，新增：

```json
{
  "dataset_key": "sw2021_l1_pilot_eod_v2",
  "status": "unavailable",
  "expected_trade_date": "2026-11-17",
  "actual_trade_date": null,
  "publication_id": null,
  "quality_state": "missing",
  "freshness_state": "awaiting_eod",
  "target_industries": 9,
  "verified_sample_industries": 0,
  "reason_code": "INDUSTRY_MARKET_SNAPSHOT_MISSING",
  "provider_calls": 0,
  "model_calls": 0
}
```

`quality_state`与`freshness_state`分开：昨天完整的数据仍可质量合格，但不是今天盘中数据；进程ready也不能把行业missing改成ready。已发布试点即使9/9，用户回答仍使用partial范围说明，沿用现有v5语义。

### 10.3 读取规则

1. 服务端固定本轮cutoff，查询正式环境可用的head/publication，校验available_at不晚于cutoff。
2. 优先目标交易日有效版本；没有时寻找政策允许展示的最近已完成交易日，明确实际日期及数据年龄。
3. 新批次无效不应遮挡旧的合格发布；如果旧版本已撤销，则不得回退到它。
4. 新建议以交易日计龄，阈值作为独立freshness策略配置。现有自然日4天规则不能未经回归静默替换。
5. 固定一次publication对象供正文、状态、表格与证据使用；生成过程中指针更新，不得让一条回答混合两个版本。
6. 缺失时给简洁说明和通用观察维度；不显示已覆盖样本，不给假进度或确定原因，不诱导已关闭财报。

### 10.4 v5/v6及未来扩围

行业当前证据为`version=5,kind=industry_market`；`version=6,kind=market_bundle`主要承载个股行情及相关证据，不能因为“版本号更大”就把行业数据硬塞进v6。

首版v2存储继续投影为v5已允许的9行业格式。新增适配器固定映射：v5的`batch_id`取不可变v2 publication ID，`input_hash`取封存输入摘要，`fetched_at`取本发布所用输入的最晚观察时间，`published_at`取正式promote事件的可用时间；每一行与scope引用完全一致。原始报价批次和成员引用保留在服务器发布记录中。

**不得给v5 scope直接添加publication_id、policy_version等未知字段**，现有Pydantic模型使用`extra='forbid'`。若确需公开新字段，应升级证据协议；内部关联可通过已存v5 batch_id查询。旧v5快照的内容及其batch_id解释保持原样，不能根据新表重新生成。

扩展全L1时另行定义新证据版本（如v7，须在仓库确认未占用后冻结），同步后端模型、payload大小限制、公开元数据、前端解析及回切测试。保留v5解析，未知版本拒绝而不错误套用官方指数或官方新闻标签。

`chat_service.save_assistant_message()`现有消息与证据保存流程继续使用；需用真实PostgreSQL事务测试确认最终commit/rollback整体原子性。回读只验证已封存快照，不再调用供应商或重算成“最新答案”。

## 11. 调度、容器与部署

### 11.1 现有有限任务

路径：`/opt/tradingagents/collectors/shared-daily-e1fc/`；unit名称仍带e1fc，但update269中实际固定应用镜像已是d425。判断运行版本应看镜像ID、源码标签和manifest，不只看文件名或Description。

现有任务只批准北京时间2026-11-17的16:10、16:20、16:30，主机和容器允许窗口为16:10至17:00，`Persistent=false`。这不是长期调度，也不保证三个时点都真正启动：相同oneshot服务仍在运行时，后续timer触发不会另起一个实例。[systemd timer行为](https://www.freedesktop.org/software/systemd/man/latest/systemd.timer.html)

原业务采集器摘要为`7e8a7ec2d8b300e2c9c0ba32277a18748b9c17c31720072aa2cb95128e3ecbd9`；update269任务清单摘要为`15106dd51e548e858fb7d0b0fc316a9276a49beb5c104480f8067a7a69b6f23a`。改采集器后必须新冻结镜像与manifest，不能跳过旧哈希检查或只改服务器文件求通过。

### 11.2 长期调度待开发设计

- 建立单一任务所有者；新v2 collector正式启用前停止旧的同数据集写入任务，锁内切换，保留旧配置回退。
- 新配置显式指定日期范围、北京时间窗口、最多3次run及最短10分钟间隔；长期化是新的配置变更，不在本文编写时执行。
- 新runner必须有持久化`next_retry_at`和到期恢复检查。周期检查可只读run账本；仅有待重试、窗口和预算均满足时才调供应商。
- 不采用“多个10分钟触发+13分钟超时就等于3次重试”的假设；验收必须覆盖长任务占用和错过时点。
- 宿主重启不自动无限追补。普通日任务只处理明确目标日；错过窗口进入missed，补采走独立受控流程。
- 容器继续回环/无公开端口、只读根文件系统、最小capability、资源和总超时限制；数据库/数据源凭据服务器侧注入，模型密钥为空，关闭所有财报/生成开关。
- 采集worker作为独立固定版本维护，manifest记录API/数据库/证据协议兼容范围。避免每次只改前端都被迫重建采集器；但不得为方便而删除现有镜像、源码或schema校验，兼容范围必须显式列出并经回归。
- 原始日志私有，公开journal只输出结构化摘要。停止timer只阻止后续触发，不能被描述为已经取消正在运行的采集。

### 11.3 请求和资源预算

现有完整尝试约由1次日历、10次成员、1次日线组成，即基础12次；3次尝试基础上界36次，不包含未来新增目录、证券/停牌、分片或探测调用。这是代码路径估算，实际用回执计数。

新配置应在启动前计算`planned_requests`，提供单次、当日和数据账号共享限制，所有重试/探测也计数。对权限等确定不可重试错误及时停止；对网络/限流在窗口与剩余次数内重试，不多层重试相乘。

数据供应商调用可能受数据协议/额度约束，不能因为模型调用为0就称整个数据链路零成本。本文不增加数据账号权限或付费额度。

## 12. 迁移与发布步骤

| 步骤 | 开发/运维动作 | 必须留下的工件 |
|---|---|---|
| 1 冻结 | 从d425已知基线创建独立分支；记录当前服务器版本和schema | 源码提交、现网摘要、回退清单 |
| 2 增量迁移 | 新建v2表和索引，不删除旧表；关闭v2开关时旧应用可启动 | Alembic迁移及升级/旧镜像读取验证 |
| 3 离线 | 固定合成/去敏录制样本，禁止真实网络与模型 | 质量门禁、并发、修复、契约测试日志 |
| 4 受控采集 | 新固定镜像、明确日期、请求上限；只写v2候选，不动正式head | 实际请求/成员/报价回执和失败分类 |
| 5 影子发布 | 同候选读取器复算、构建v5证据、验证日期/覆盖 | 输入输出摘要、9行业质量报告 |
| 6 正式发布 | 事务切换v2 head和读路径开关；保留上一指针和事件 | promotion回执、正式readiness结果 |
| 7 真实聊天 | 登录后发送行业问题，打开证据，刷新与历史回读 | 真实截图、消息ID、证据摘要、账号归属结果 |
| 8 连续验收 | 两个实际交易日、负载、断网/超时/回切、模型账本核对 | 独立验收报告、遗留问题清单 |

发生质量异常时先停止新发布、撤销或回退head，并保持正确降级；不要先删表、清批次或回填当日空数字。代码回切与数据指针回退是两项独立动作，都需验证。

## 13. 可观测性与排障

### 13.1 最少指标（名称为建议）

| 指标 | 维度 | 用途 |
|---|---|---|
| `industry_run_total` | 日期、phase、status | 确认真的执行、失败在哪里 |
| `industry_provider_requests_total` | endpoint、结果类别 | 核对预算及接口权限/网络 |
| `industry_constituents_total` | 分类版本、行业 | 发现成员异常变化 |
| `industry_coverage_ratio` | 发布、行业 | 原始比例，不只保存展示值 |
| `industry_verified_l1_count` | 目标日、dataset | 区分0/部分/9行业 |
| `industry_publication_lag_seconds` | 目标日 | 实际available_at相对计划时点延迟 |
| `industry_read_seconds` | readiness/tool/replay | 找出请求时全表复算瓶颈 |
| `industry_evidence_integrity_failures_total` | 版本/原因 | 发现损坏或跨版本解释 |

日志关联键：`run_id、request_id、dataset_key、trade_date、publication_id、batch_id、release_id`。账号、令牌、原始持仓和完整环境不进入日志；高基数字段如run_id不作为长期监控标签。

建议告警条件：预期发布截止仍无有效head；成员权限/身份异常；覆盖下降或归零；有published记录但读取器无有效行业；run超时且lease过期；回读摘要不一致。告警推送仅接入已有授权渠道，不在本轮文档任务自动发送消息。

### 13.2 当前可以执行的只读检查

以下命令是现有服务器包装，不会主动采集。输出保留服务器，不粘贴私有日志或环境。

```bash
sudo systemctl show panxiao-shared-daily-e1fc.service -p ActiveState -p Result -p ExecMainStatus -p ExecMainStartTimestamp
sudo systemctl list-timers panxiao-shared-daily-e1fc.timer --all
sudo python3 /opt/tradingagents/collectors/shared-daily-e1fc/run.py inspect
```

通过已有数据库管理连接执行以下查询；它们对应旧表，**不是v2表已经存在的声明**。

```sql
BEGIN READ ONLY;
SELECT id, trade_date, state, attempts, requests, fetched_at, published_at, input_hash, failure
FROM shared_daily_batches ORDER BY trade_date DESC LIMIT 5;

SELECT b.trade_date, b.id, COUNT(q.ts_code) AS quote_count
FROM shared_daily_batches b
LEFT JOIN shared_daily_quotes q ON q.batch_id = b.id
GROUP BY b.trade_date, b.id ORDER BY b.trade_date DESC LIMIT 5;

WITH recent AS (
  SELECT trade_date, coverage FROM shared_daily_batches ORDER BY trade_date DESC LIMIT 5
)
SELECT b.trade_date, e.key AS industry_code, e.value->>'status' AS industry_status,
       e.value->>'eligible_count' AS eligible_count,
       e.value->>'constituent_count' AS constituent_count
FROM recent b
CROSS JOIN LATERAL jsonb_each(b.coverage) AS e(key, value)
ORDER BY b.trade_date DESC, e.key;
ROLLBACK;
```

排查顺序：无run→调度/窗口/固定版本；有run无源请求→配置/锁；源失败→分类权限/网络/限流；有日线无成员→成员接口；成员齐覆盖低→缺行及规则；数据库有发布聊天无结果→读路径、日期/哈希/契约；正文有结果证据打不开→快照构建、事务、归属及版本解析。

## 14. 测试矩阵与通过标准

复用`test_shared_daily.py`、`test_industry_market_brief.py`、`test_chat_g2_data_and_replay.py`及现有采集包装测试，新增下列有区分能力的用例。

| 场景 | 预期 |
|---|---|
| 非交易日 | market_closed；不查询成员/日线；不制造当日publication |
| 上午/错日期/无时区 | 在供应商调用之前拒绝 |
| 成分全部无权限，日线成功 | 无行业publication；非成功业务状态；原因可追踪 |
| 只有1个合格L1 | 可显式partial展示；不能宣称9行业业务验收通过 |
| 一个行业只有89.96% | 不得因显示90.0%通过 |
| ST/停牌/退市/缺代码映射 | 各自明确规则和原因；行业与热股样本不混淆 |
| 2000成员或6000日线边界 | 标记截断风险，完成分片与全集核验前不发布 |
| 错交易日、重复冲突、字段缺失、NaN、单位错误 | 隔离或整批拒绝，无模型补值 |
| pct与源昨收不一致、除权样本 | 按源口径和已解释容差核验，不错误套上一日close |
| L1交叉成员、L1/L2混排 | 受影响行业拒绝或正确分层，不双计 |
| 两个主机同日启动 | 仅一个活跃写入者；同幂等request_id不重复源请求 |
| 拉取后崩溃、验证后崩溃、promote后崩溃 | 可根据run/event恢复，不丢失已发布状态，不盲目重采 |
| 任务>10分钟、跨timer时点 | 不把错过触发计为已尝试；后续恢复受窗口和预算限制 |
| 同日修复revision2 | revision1内容不变，head原子切换，旧聊天摘要不变 |
| 最新候选无效、上一发布有效 | 不被无效候选遮挡；明确旧数据日期 |
| 周末/长假/盘中询问“今天” | 交易日历计龄；旧EOD不冒充当前盘中 |
| 另一账号读取消息证据 | 按现有授权策略拒绝，不能越权 |
| 刷新/历史证据/并发发布 | 同条消息数据一致，供应商和模型调用增量均为0 |
| 数据撤销与代码回切 | 可恢复兼容读路径；新证据未知时明确拒绝，不错标 |

真实发布验收必须保存：固定提交/镜像/schema、每个endpoint实际请求数、成员版本、报价与publication ID、输入/输出哈希、9行业覆盖与排除原因、实际日期、真实登录消息及证据摘要。合成数据测试不能代替此项。

性能指标先作为**待测目标**：同一发布被50个并发用户读取时，行业readiness/快照查询P95不超过500ms；行业聊天首个有效内容P95不超过2秒；过程中供应商/模型调用0、数据库连接无持续增长。记录测试机器、连接池、冷/热缓存与错误率，达不到时修复或调整范围，不能无测量宣称通过。

试点通过标准：连续两个真实交易日目标9/9行业达到90%门槛、发布及证据可复算、真实账号回读和隔离通过、故障恢复/回切通过。若只完成1/9，应交付明确partial范围及剩余清单。

## 15. 开发拆分与交付顺序

| 编号 | 优先级/负责 | 修改或新增位置 | 完成标准 |
|---|---|---|---|
| IND-01 | P0 后端/数据 | 新provider probe、`tushare_http.py` | 真实受控回执可区分权限/网络/空值/格式；预算可计数 |
| IND-02 | P0 后端/数据 | 成员目录/版本与纯质量函数 | 9个L1目标固定，样本分母及字段口径一致，边界测试通过 |
| IND-03 | P0 后端 | v2模型、Alembic及repository | 原表不动，新版修复不覆盖旧版，旧镜像可启动 |
| IND-04 | P0 后端/数据 | 新collector/orchestrator | collecting、validation、publication分离；全成员失败不发布 |
| IND-05 | P0 后端 | `industry_market_brief.py`、工具、readiness | 读不可变发布，不在请求中抓供应商或全量计算 |
| IND-06 | P0 后端/前端 | `chat_evidence.py`、`ChatEvidencePanel.vue`、状态工具 | v5兼容、同一publication、真实日期/覆盖、回读不调用来源 |
| IND-07 | P0 运维 | 新固定manifest、调度/runner、回退清单 | 明确窗口/次数/总预算、超时恢复、来源错误不会无限重试 |
| IND-08 | P0 QA | PostgreSQL集成、录制样本、真实浏览器验收 | 全链路工件齐全；发布与业务状态不混淆 |
| IND-09 | P1 数据/后端 | 目录驱动的全部L1、新契约版本 | 动态集合覆盖报告、旧证据保持可解释 |
| IND-10 | P2 数据/后端 | 独立盘中/事件链路 | 另行数据接入与时效验收，不借用EOD冒充 |

实施顺序为IND-01/02定义数据事实，再IND-03/04形成版本化发布，然后IND-05/06接入聊天，最后IND-07/08正式运行验收。前端展示不应成为等待采集修复的唯一工作；数据发布也不能绕开证据与任务契约。

估算供排期使用：在账号权限和数据协议已满足、现有部署环境可复用的前提下，首个9行业可恢复闭环约需4—6个工程工作日，真实两个交易日观察另计。权限、源异常和节假日可能改变交付时间；不承诺16:10触发后即可全功能可用。

## 16. 最终交付包

开发提交应同时包含：独立源码提交及变更清单、增量迁移、数据字典/策略版本、固定镜像与manifest、去敏来源回执、质量报告、测试与负载结果、发布/撤销/回退操作说明、真实聊天及证据回读工件，以及明确的未通过事项。

最后按四个问题验收：**数据是否真实取得、样本是否达到约定、发布是否可恢复、用户是否能读到并回查同一份证据。** 程序启动、timer active、测试数量或推荐卡片正常，均不能替代这四项。
