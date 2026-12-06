# 行业 v2 第三批：共享请求账本、collector 与恢复

基线：`74bf671150b6b7f7a4cd4dabbedaab93c5d9f06a`。本批为本地开发与隔离验证，未连接生产、未调用真实供应商、未部署、未审批真实额度。两个v2开关及财报/全文/模型开关均未开启。

## 交付链路

```mermaid
flowchart TD
    A[固定清单、同日窗口、请求计划、显式执行开关] --> B[原子登记run、worker、期限、预算根ID]
    B --> C[PostgreSQL账号额度及请求ID预留]
    C -->|新预留确认成功| D[唯一受限HTTPS出站]
    C -->|未确认/重放/超限/旧token| X[不发送]
    D --> E[私有原始归档与回执]
    E --> F[追加结果：完成/失败/未知]
    F --> G[固定profile、独立范围、正式准入器、九行业质量核验]
    G --> H[封存候选 ready；不自动promote]
    B --> I[续租、取消、硬期限]
    I --> J[进程死亡确认后显式恢复]
    J --> K{同一预算根与固定slot}
    K -->|已确认回执| E
    K -->|未知| X
    K -->|已登记429且明确指定重试| C
```

## 1. 同账号共享账本

新增六表：provider_accounts、provider_credentials、provider_budget_policies、provider_requests、provider_request_outcomes、industry_run_events。ORM元数据与迁移一起登记，避免未来autogenerate将审计表误判为多余表。

- 稳定account_ref由受信任运维配置指定，**不从token推测真实账号**。多个轮换key登记到同一scope；同一个token指纹不能登记成两个scope。只保存token的SHA256，不保存明文。
- 请求ID全局幂等锁→账号锁→数据任务锁；在同一事务核验凭据、有效审批、日额度、跨午夜滚动分钟额度、每任务上限和有效fencing token，然后插入预留。HTTP不持有数据库连接。
- COMMIT没有明确成功，不返回True，不发HTTP。预留永久进入历史计数，超时、取消、响应丢失均不退款；预留数不等于供应商成功处理数，须结合回执的HTTP状态/response_complete区分已确认与未知；每日/滚动分钟窗口按服务器时钟计算。
- 请求与结果均追加保存，不能UPDATE/DELETE；unknown可以追加已确认结果，已确认终态不能被后来的unknown降级或被相反终态覆盖。
- 自动重放不会发送；只有账本已记录failed/rate_limited、明确指定重试且预算仍足够，才可登记一次后继请求。未知请求先停调核对，不自动分配新ID“再试一下”。

### 覆盖范围与必须核对的前提

仓库内实际HTTP发送收敛到两个入口：`tushare_http.py`与`industry_source_client.py`，均使用PostgreSQL账本。TushareClient原SDK路径改走HTTPS公共边界；refresh_shared_daily、行业热股、市场同步、估值探测和chat_source_sample复用该边界。原SDK初始化不再调用set_token或构造另一条SDK出站路径。

**这是已识别仓库代码路径的覆盖，不是对生产所有进程的证明。** 同一真实供应商账号的所有生产者必须使用同一个权威PostgreSQL账本及正确的稳定account_ref。不得在另一个隔离库给同一真实账号另建一套额度；使用独立供应商账号，或在同一权威库内做shadow隔离。其他服务器、旧镜像、人工脚本及不同key真实归属都必须盘点。当前未核查生产，不能声称已覆盖未知生产者。

新代码缺少预算注册/凭据绑定/有效政策时，**所有Tushare出站都拒绝，即使v2开关关闭**。这是有意的部署前置条件，不是可静默上线的兼容配置。审批不会由启动或collector自动创建，也没有fail-open开关。

## 2. 有限collector

新增 `backend/scripts/collect_industry_v2.py`。默认只列计划，只有显式`--execute`、执行身份和collection开关一致才启动；没有长期timer，也不会自动切正式head。

清单包含：版本、shadow_acceptance用途、账号scope、release、image、j4 schema、目标日期、同一北京时间日期的16:00后窗口（最长两小时）、单次运行硬期限（最多900秒）、最大请求数、完整固定SourceProfile和独立范围归档ref。上述秒/次上限是本地工程边界，**不是供应商额度或交易所规则**。

计划请求数按profile实际L2子类计算：日历1 + 分类2 + 主数据8 + 停牌/日线2 + 九个L1 + 试点全部L2子类；即22+L2子类数。测试的每行业一个合成L2时为31；不能把31当成真实profile的调用量。

- 所有实际请求直接构造PostgresAccountPermit，不接受测试permit工厂或CLI参数选择替代permit。
- 先查并核验日历；休市仅一次日历请求，记录market_closed，无日线/成员请求或publication。
- 开市后才要求独立范围材料，再采集共用输入及成员；时点、scope、archive、profile进入正式ArchivedInputAdmission，计算仍由既有Decimal模块完成。
- 单个成员源的明确失败可隔离该行业，保留其他合格行业；共用输入、限流或未知请求失败停止。不能把未知响应当普通“无数据”继续重试。
- ready只表示候选已封存，**不是正式发布或业务放行**。真实shadow/promote、登录对话及两个交易日仍为后续步骤。

### 独立范围材料不是自动生成的真值

清单的independent_scope_ref引用服务器私有签名归档：effective trade_date、profile_ref、证券全集、九行业成员集合、reviewed_by及独立原件URL/哈希。执行时校验文件存在、原始摘要、日期/profile绑定，并比较证券及成员集合。URL只作证据记录，不由程序动态抓取或执行。

HMAC只证明受信任归档方登记过该映射，reviewed_by字段也不等于完成真实专业签核。此模块**没有新建交易所/申万独立采集器或自动证明人工映射正确**。生产profile、真实独立原件、映射及审核都仍待提供和验收，不能用测试材料替代。

## 3. 恢复与取消

- 运行登记与worker身份、manifest hash、期限、预算根ID、每运行请求上限原子提交，避免登记成功后丢确认留下无归属任务。
- slot请求ID由预算根ID与slot确定；重启后从账本找回已确认回执，归档/参数/身份仍须吻合。不重复请求日历或已完成数据。
- 续租只允许最新、未过期、未取消的token，且不能超过批准的硬期限；过期租约不能自我复活。预算预留事务也核对lease，取消/失效后不能再取得新请求额度。
- 正在执行的请求可能已经被来源接收；取消会关闭本地HTTP任务并保留计数，不能保证撤销对方处理。在途结果可以追加到原请求账本供核验，不授权旧worker修改checkpoint或发布。
- 超时/取消/失败有终态；到期的当前owner可以记录自身失败，不能覆盖新owner的状态。
- 租约过期不等于进程死亡。当前确认器核对Linux /proc的host、boot、PID namespace、PID及启动ticks；仍存活则拒绝，缺失或PID重用后登记签名证书及不可变事件。namespace不可观测或跨主机时拒绝，不以“看不到PID”猜测已停止。
- 没有worker登记、没有任何预留且已过期的旧版空任务，只能显式abandon/recover；新token使旧实例以后也不能登记/发送。新版collector已采用原子登记，不再产生该缺口。
- 当前恢复限定同一固定清单、日期和批准窗口。窗口外/跨候选不自动延时、扩额或伪装复用旧回执；需要新审批。封存候选的后续发布也仍受原lease门禁约束，跨窗口移交未在本批放行。

本机的死亡确认验收使用/proc夹具；**没有验证目标Linux PID namespace、整机/容器重启后的平台确认与回切**。实际部署宜保留可观测的受控worker namespace；不可观测的容器退出需另补可信平台确认，当前不会绕过。

## 4. 新配置、迁移和操作入口

新增 `TUSHARE_ACCOUNT_REF`，默认空（无效），由运维为真实供应商账号登记稳定scope。其余token沿用服务器配置，不在命令行或文档中粘贴。

迁移：`i3d4e5f6g7h8 → j4e5f6g7h8i9`。空库允许往返；任一预算/运行审计数据存在即阻止破坏性降级。旧数据与证据不删除。旧i3/h2镜像的严格schema检查可能拒绝j4，**不能将它们直接当作已验证回切镜像**；需支持j4和预算边界、但可关闭v2读路径的兼容版本。

新增入口（当前仅源码存在，未部署到服务器）：

```bash
# 在固定源码根目录；列计划不会访问供应商或创建额度。
backend/.venv/bin/python backend/scripts/collect_industry_v2.py \
  --manifest <服务器私有manifest.json> --manifest-sha256 <该文件原始SHA256>

# 只读运行/请求/错误分类/质量报告；不会采集。
backend/.venv/bin/python backend/scripts/collect_industry_v2.py --status-run <run_uuid>

# 取消后续步骤；在途计数保留。
backend/.venv/bin/python backend/scripts/collect_industry_v2.py --cancel-run <run_uuid>
```

`provider_budget_admin.py`默认dry-run，只有显式`--approve`才登记政策。参数包括日/滚动分钟上限、有效区间、canonical manifest hash和审定actor；必须由已有服务器运维权限执行。**不向普通账号开放审批API、不自动授权角色，也未执行真实审批。**

清单有两个摘要：CLI参数校验原始文件SHA256；计划输出canonical_manifest_hash用于预算政策与来源回执的规范JSON摘要。它们可能不同，应随同一份清单一起冻结，不能混填。

真正执行还要求：production profile与独立材料已验收；所有同账号生产者接入权威账本；有限政策已批准；固定镜像/schema一致；collection开关经批准开启；私有HMAC key文件与archive已准备。执行flag不会打开read开关、财报或模型，也不会promote生产。

## 5. 本机证据与未放行项

- 真实临时PostgreSQL17：原子额度、跨午夜、轮换key、两独立进程同键/不同键、回滚/提交确认丢失、共享同步HTTP/原SDK/归档客户端限额、不可变审计。
- 真实collector + 替代HTTP + 合成profile/独立映射：九行业封存、局部成员失败保留八行业、休市、已知429恢复、未知请求停调、硬超时、取消拒写、原子worker登记。
- 既有来源准入/旧批次/v5聊天与跨账号回读回归仍保留。金融报表与前端本批未修改，不据此声称全站测试或生产验收通过。
- 数量、固定提交、范围、日志、合成质量报告、离线SQL与复跑脚本见本批更新报告。合成质量报告会明确标记synthetic_only，不能用作真实九行业交付证明。

仍待：真实账号/生产者覆盖盘点；正式profile与独立范围；目标环境预算及源接口受控验收；真实shadow发布、登录/证据回读、负载与兼容回切；连续两个真实交易日。交易日历时效/readiness仍是另一后续项，没有因collector完成而自动解决。

实现参考：[PostgreSQL事务级锁](https://www.postgresql.org/docs/17/explicit-locking.html)、[SQLAlchemy多event loop与NullPool](https://docs.sqlalchemy.org/en/20/orm/extensions/asyncio.html#using-multiple-asyncio-event-loops)。本机桥接使用独立短连接，不能用本机测试推断目标负载性能。
