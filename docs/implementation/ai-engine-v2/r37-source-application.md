# suggest37 后续：来源到答案的私有收盘记录链

日期：2026-11-24，America/New_York。**本轮交付隔离应用接线，不接生产，不代表正式来源或120条验收通过。** suggest37已通过的受管单次零模型恢复和来源只读适配不再列为“尚未独立复验”；本轮新增数据包、时间契约及业务接线仍需独立复验。

## 实际实现

```mermaid
flowchart TD
    A[服务器认证与证券/发布ID/截止时点] --> B[实际来源适配器核验权限和原始归档]
    B --> C[单证券名义收盘记录]
    C --> D[owner绑定的数据包与受控事实许可]
    D --> E[短事务保存不可变快照]
    E --> F[既有V2轮次登记与唯一派发outbox]
    F --> G[独立worker领取；再次核对来源]
    G --> H[仅收盘记录模板；部分回答]
    H --> I[同事务提交答案/证据/SSE事件/终态]
    I --> J[一致快照回读并释放数据库连接]
    J --> K[回读原件与owner/数据包再核验]
    K --> L[JSON/SSE/证据回放；不再生成]
```

- `source_packets.py`：实际调用已审来源适配器，生成 `StandardDataPacket`、名义收盘事实、原件依赖、唯一语义许可和固定模板。不是把任意前端JSON改名为“已核验”。HTTP只接收完整证券身份、发布ID和截止时间；报价、因子、owner、approved等额外字段拒绝。
- 快照身份由owner、发布、截止时点、审核引用及来源摘要确定。同输入并发写一份快照；每证券修订号在短事务内串行分配，不持连接读取归档。写事务复用已审的独立会话清理边界，无新生产DDL。
- `postgres_runtime.py`：显式配置来源适配器后才能使用非fixture快照。生成前按owner回读来源并重建相同数据包；历史正文、上下文、模板、快照及原件重新绑定，禁止只改正文和摘要后绕过来源。原件读取始终在数据库会话释放后进行。
- `source_application.py`：私有组合工厂 `build_source_quote_slice(sessions, master, adapter, authenticate)`。复用同一个runtime、轮次服务和outbox；没有HTTP内worker、旧链兜底双派发、模型调用或供应商下载。未在 `app.main` 注册，也未增加生产worker或发布镜像。

## 未知源时间不能补造

现有来源行没有供应商事件时间/发布时间，因此 `TimeBasis` 增加 `recording_basis`：

- 既有默认 `source_published` 保持要求已知事件时间和来源发布时间，原事实不能通过置空来绕过。
- 新 `observed_close` **仅**许可单交易日、名义收盘、CNY、固定因子版本及 `archived_close` 谓词；事件时间和来源发布时间必须为空。其他指标、财报或新闻不能借用此分支。
- 保留真实首次观察时间、来源发布流程的验证时间和登记发布时点；不以验证重放发生的现在，替换历史来源验证时间。源时间空不会显示实时、已收盘或最新交易日已确认。
- Guard要求 `source_time_unknown` 限制及专用模板；即使引用ID正确，也不能套用普通报价模板。

当前输出固定为 `freshness=unknown`、`trading_status=unknown`、`completeness=partial`、`answer_completeness=partial`、`model_status=disabled`。正文说明这是证据所列交易日的名义收盘记录，不能作当前实时价。`1/1`覆盖仅表示这一条证券记录，不表示全市场或行业覆盖。不能据此宣称已回答实时价、行业榜、新闻、涨幅排名或综合研究。

## 私有接口合同

| 接口 | 输入/行为 | 返回与限制 |
|---|---|---|
| POST `/api/v2/source-quotes/snapshots` | 已认证owner；`publication_id`、`entity_id`、带时区 `as_of` | 受控数据包；同owner与同输入确定性复用snapshot ID，不调用付费服务 |
| POST `/api/v2/chat/turns` | 既有ChatRequest与UUID `Idempotency-Key` | 202及原run，登记派发，不执行worker |
| POST `/api/v2/chat/stream` | 同一合同和同一个key | 原轮次事件；同键不重复生成 |
| GET `/api/v2/chat/runs/{id}` | 已认证owner | 持久终态和同一个答案ID；重验来源 |
| GET `/api/v2/chat/runs/{id}/evidence` | 已认证owner | 同一证据、原始数据包及来源引用 |
| GET `/api/v2/chat/runs/{id}/events` | 可传 `Last-Event-ID=run:seq` | 只读恢复，不执行模型、行情API或新派发 |

401为未认证，403为用途或owner不符，404为轮次/发布不可读，409为版本/同键/游标/快照冲突，422为不合格入参，503为来源、原件或完整性验证不通过。无隐式重新生成。私有工厂仍需由目标环境接入真实认证、受保护网络和限流后才能做真实登录及负载验收；本机替代认证不计真实登录。

已导出 `QuoteSnapshotRequest.schema.json`，更新 `EvidenceContext.schema.json` 的条件时间字段；保留其他接口。新增Schema不代表已冻结生产候选。未改参考包以迁就实现。

## 实际材料与任务对应

本轮继续只读核对服务器5个运行容器及root定时任务，当时未发现活动中的 `collect_industry_v2.py` 命令或该命令的root cron项，也未匹配到目标路径名包含archive/industry/acceptance/sources的挂载。

这只覆盖当时进程、root cron和特定挂载目标命名，**不证明没有其他用户、其他调度器、通用data挂载或其他归档目录**。本轮没有再次查询数据库计数；采集/发布为0的结论仍引用update_295的保存记录。

本轮私有记录在服务器：`/var/lib/tradingagents-acceptance/ai-v2-source-inventory/source-runtime-933595002dc044668738ef14f2e598a1.json`。完整进程路径/配置元数据留服务器，本机只留计数和记录路径。未运行collector或改开关。

本批工件 `material-task-map.json` 将用户已确认事项、独立通过事项、待定位文件及对应业务能力分开：

1. 用户账户/网站展示确认：已完成，不重问。
2. 具体适用协议及补充授权、接口有效期：待实际文件核验；积分/通用网页不能替代对应文件。
3. 证券主数据：保留既有投影摘要，仍缺上市/退市日期和规范映射审核，不伪造历史来源。
4. 分类profile、独立范围材料、原始响应/回执：尚未齐备；不能生成生产准入记录或把测试profile登记为正式。
5. 收盘记录应用接线：本机已实现；其他市场/行业/排名/新闻等任务适配仍未完成，120条不因此启动或填通过。

## 本机验证及剩余门槛

新增回归验证HTTP→真实隔离PG→原始归档→数据包→单次提交→JSON/SSE/断线恢复/证据回读；覆盖伪造前端价格、跨owner借用快照、并发准备一次保存、重算数据包摘要仍不能覆盖原件、原件丢失后拒绝历史数值、无源适配器拒绝执行、未知时间不能借给别的指标或实时模板。供应商响应、协议和认证均为合成替代，不计真实来源或登录验收。

保留原136项及R37独立反例，当前新增代码仍需独立审阅。未修改前端、部署、生产schema、预算、角色或能力开关；无付费模型或供应商数据API。V2继续不接生产，财报/全文/付费决定不变。

后续须先获得实际受授权输入并完成profile审核，用本私有切片实料复验，再完善其他已宣称任务，冻结同一候选，执行120条真实应用及目标环境登录/多轮/负载/回切/交易日观察。材料未齐时保持阻断，不使用合成测试代替。
