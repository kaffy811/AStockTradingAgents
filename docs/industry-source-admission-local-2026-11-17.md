# 行业 v2 第二批：来源准入本地实现

后续追加：共享预算与collector已有[第三批本地实现](industry-collector-ledger-local-2026-11-17.md)，原有“尚未实现”条目表示本文件交付时点；真实供应商与目标环境仍未验收。

本轮基线：`fe29fa614373c6bdf2da12f673c0625b2286b982`。本地开发，不部署、不采集真实供应商、不调用模型。两个 v2 开关及财报/全文生成的关闭状态未改动。

## 本批完成了什么

已把“填写 completeness/verification_ref 就准入”改为“从受信任归档重新构造输入并逐项比对”。repository 默认没有校验器时拒绝新增封存；新 promote 和指针回退也重新核对来源归档，不能通过 rollback 绕过。旧答案和已提交事件仍可回读，恢复提交回执不会重新发布数据。

```mermaid
flowchart TD
    A[批准的账号预算预留\n持久共享账本仍待实现] -->|新预留明确成功| B[固定HTTPS来源\n接口与参数白名单/超时/大小限制]
    B --> C[私有原始文件 + HMAC请求回执]
    C --> D[固定目录版本与分片计划]
    D --> E[原始哈希/签名/账号/候选/时点校验]
    E --> F[主数据分片对照/成员父子对照/日线缺口解释]
    F -->|单行业不合格| G[隔离该行业并保留原因]
    F -->|共用输入不合格| H[整批拒绝并记录admission终态]
    F --> I[构造RecordedInputs并与提交值逐项绑定]
    G --> I
    I --> J[原v2质量/版本发布/v5聊天证据]
```

## 文件与接口

| 文件 | 实现 |
|---|---|
| `industry_source_archive.py` | 0700目录、0600文件、限定大小、目录描述符相对访问、禁止符号链接/路径输入、内容寻址、写入原子提交、跨线程/进程写锁、HMAC签名 |
| `industry_source_client.py` | 异步固定HTTPS来源；禁止重定向/继承代理；六个API及参数白名单；结构、重复字段、行宽、has_more、行数上限检查；稳定错误分类；私有请求回执 |
| `industry_source_admission.py` | 固定SourceProfile、SourceBundle、签名回执与原始文件核验、成员及主数据分片对照、明确停牌解释、生成/比对输入、发布时重新核验 |
| `industry_publication_quality.py` | 记录归档bundle及准入策略，保留每行业来源失败；与既有Decimal、覆盖门禁共用 |
| `industry_publication_repository.py` | 必需的准入依赖、失败阶段落账、归档绑定封存/发布/回退、已提交回执恢复不重发 |

`ArchivedTushareClient.fetch(request_id, endpoint, params)` 返回私有 receipt SHA；不返回任意URL或日志中的源响应。原始响应和去敏请求元数据分开保存，**请求正文中的 token 不写入回执**。响应本身可能包含供应商错误文本，仅保留在私有归档，不输出给用户。

已支持的受限请求形态：trade_cal的SSE日期区间；index_classify的SW2021 L1/L2；index_member_all的单个L1或L2及is_new=Y；stock_basic的L/P及全量或SSE/SZSE/BSE；同日daily和suspend_d。没有臆造分页参数，不接受自定义URL或额外参数。

## 信任与完整性边界

1. **签名不是供应商真实性证书。** 独立服务器HMAC密钥证明回执由受信任的归档写入方登记，结合固定TLS来源和部署身份保护流程；无法抵御服务器进程/签名密钥被攻陷。归档writer、校验器注入和配置属于受保护任务内部，不向用户或RAG开放。
2. **目录先固定版本。** SourceProfile由可信发布配置提供，明确L1/L2目录及交易所最低样本数；SourceBundle只能引用该摘要。当前没有提供真实已签核的生产profile。分类变化必须重新核验，不能运行时自动接受同一响应为自己的取全证明。
3. **主数据范围对照。** L/P分别比较全量与三个交易所分片，代码、后缀、交易所、上市状态/日期和记录内容一致；单次达到上限或分片缺失即拒绝。最低样本数是异常门槛，不是独立的全市场取全证明。
4. **成员范围对照。** 使用固定目录的全部L2子类，逐行对照L1集合与L2并集；重复、遗漏或层级不一致隔离该行业。不会只凭“小于2000”或“verified”判定完整。有效期及L1交叉仍交给既有质量函数校验。
5. **日线范围对照。** 同日上市L主数据减去明确全日停牌集合，与实际日线证券集合严格相等；P和停牌缺行不擅自移出行业覆盖分母。日内停牌不能当全日停牌。无法解释的缺失/额外证券阻止整批发布，绝不填零。
6. **一致性并非绝对无遗漏。** 同一供应商多个视图若系统性一起漏报，本地交叉校验仍可能发现不了；真实采集必须再对照独立可核验的证券全集/成员变化、停复牌及数量基线。现在不能宣称已有生产完整性证明。
7. 同一天获取的资料、服务器cutoff、实际发布事件分别保存；is_new=Y不能伪装历史成员快照，文件mtime不能替代观察时间。

原始文件摘要、回执和bundle均内容寻址，HMAC密钥不存放在归档中。真实部署时由服务器安全配置注入独立的32字节以上密钥，不复用模型或Google密钥、不打印或导出。**本轮没有生成生产密钥或新增可用环境配置入口**，这些在后续collector工厂接入时完成。

## 请求预算：强制接口，不冒充已实现账本

每个HTTP尝试前必须调用 `RequestPermit.reserve()`；permit的account_ref必须匹配客户端的固定账号范围，只有严格布尔True才允许发送。缺少permit、返回未知值、异常或重复请求均停止；无隐式重试，取消/超时不退回已消耗尝试。异常日志只输出请求ID和稳定类别。

**真实的账号共享PostgreSQL计数、速率/日额度、跨worker抢占、完成/未知状态及服务端可重试登记仍未实现。** 当前没有生产permit实现或可执行真实collector，因此新客户端不会自动开始采集。测试使用明确标注的FixturePermit，不能作为共享预算证据。

来源错误按HTTP可确认状态区分credential_invalid、permission_denied、rate_limited，其他供应商业务码仍归provider_error，不根据错误文案猜权限。另区分transport_timeout/transport_error、empty_result、response_schema_invalid、truncation_suspected、归档错误。真实错误码映射需受控样本确认。

## 与原核心的兼容

- 新归档ref、分片失败及准入策略参与哈希并保存在现有JSON字段；无新增数据库迁移，schema仍为i3d4e5f6g7h8，旧表不动。
- 默认未配置准入校验器时，新封存会返回INDUSTRY_ARCHIVE_ADMISSION_REQUIRED。调用方应显式注入 `ArchivedInputAdmission`；不能把旧无校验器示例直接用于新版。
- 全部一级行业失败时仍无publication/head；只有一个合格行业时保留partial范围。
- v5仍只暴露既有scope/records。归档bundle、回执、服务器文件位置不进入公开证据。
- 已封存ID及已提交事件的幂等恢复只回读原结果；如果要执行新的发布/回退动作，仍必须校验归档。源文件丢失不会悄悄换用其他文件或供应商。

## 本地验证与下一步

本批测试使用替代HTTP、合成资料、真实私有归档文件、隔离PostgreSQL和替代认证。原仓库状态机用例显式注入SyntheticRecordingAdmission，仅测试状态契约；新增来源事务用例使用真实HMAC文件与ArchivedInputAdmission。两者不能混为真实供应商验收。

复跑模块：`test_industry_source_admission.py`、`test_industry_source_transactions.py`，以及原行业/共享日线/聊天回读/数据恢复回归；最终数量、固定提交及日志见本批更新报告。

接下来依次补齐：账号共享预算与请求账本 → collector/probe和租约续期/超时恢复/休市终态 → 交易日历时效与最近失败 → 固定镜像/schema/读开关及证据回切。再取得真实来源回执、影子发布、目标登录及连续两个交易日验收。**本轮不宣称IND-01或任何生产门禁完整关闭。**

接口依据：[SW2021分类](https://tushare.pro/document/2?doc_id=181)、[成员](https://tushare.pro/document/2?doc_id=335)、[证券主数据](https://tushare.pro/document/2?doc_id=25)、[日线](https://tushare.pro/document/2?doc_id=27)、[停复牌](https://tushare.pro/document/2?doc_id=214)、[日历](https://tushare.pro/document/2?doc_id=26)。这些文档用于约束代码接口，不证明当前账号权限或今天的采集情况。
