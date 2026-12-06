# suggest33 六项修复与零模型事务闭环

日期：2026-11-24。范围：未接生产的 AI Engine V2。**本轮继续不注册 main/router、不部署、不调用模型或行情供应商，不改变现有线上能力或预算。**

## 修复对应

| 项目 | 改法 | 回归 |
|---|---|---|
| R01 任务被个股概况吞掉 | 消息/报价/模拟意图独立于实体绑定；消息需要事件能力，风险测算为 PLAN_SIMULATION；明确名称/有效指代/新公司分别绑定 | review_regressions 的消息、报价、风险三类×名称/指代；原跨公司回归保留 |
| R02 排名槽位丢失 | 自然日与交易日分别保存数量及 metric；显式日期范围验证；跌幅按区间收益升序；保留 top_k；不支持的中文数量/窗口明确澄清；TTL过期不继承 | 窗口×方向×前3/10组合、日期顺序/非法日期、过期追问 |
| R03 PIT缺口 | 新增共享 point_in_time.py；准入及最终渲染均检查观察交易日、窗口、任务范围、复权锚点、依赖快照时间。相对排名发布前必须由交易日历解析冻结起止，不能仅有“20日”就发布结果 | 2027年交易日/窗口/锚点/输入、无效和反向窗口、任务不匹配、自然日借用交易日收益均拒绝；历史正例通过 |
| R04 ID与回放 | 公开 run/answer 全部使用持久规范 UUID 字符串；envelope.turn_request_id 明确映射 DB run_id。答案仅在提交时分配ID，GET不再生成；同步 Python/SQL/Schema/OpenAPI/TS/事件cursor | 真实PG提交→status/evidence→answer_committed/done→Last-Event-ID恢复；跨owner、跨run、hash、事件run错配拒绝 |
| R05 风险旧数量 | 输入或snapshot变动同步清结果，generation失效；请求参数独立复制，响应须与当前参数/快照及代次相符；失败不残留旧数量 | 原失败回归转绿；快照切换、请求中编辑、乱序、再次计算失败 |
| R06 筛选旧候选 | DSL/问题变化清结果和确认状态；迟到parse/execute不覆盖新条件。相同条件手动恢复保留key，新条件分配新key | 原失败回归转绿；迟到响应、条件编辑、新旧key；原同key恢复用例保留 |

### 时间语义补充

- `trade_date`始终是已发生观察的日期，不能用未来业务日期代替。
- 已公告未来日程用 `official_event.planned_event_date`，允许该日期晚于as_of；披露、抓取和可得时间仍不可越界。
- `EvidenceContext.input_snapshots` 保存依赖快照的可得时间；引用的依赖没有时间证明即拒绝，不从当前事实时间推断或倒填。
- 旧参考夹具没有这份依赖目录；测试在 `tests/ai_v2_fixtures.py` 明确补充合成目录。生产代码没有“兼容旧资料就自动填时间”的分支。`docs/ai-engine-v2/reference` 为原参考包，独立通过不代表它包含本轮全部修复。
- 各种因果/财务口径仍由正式准入者和语义许可负责；日期/哈希校验不能证明供应商事实真实完整。

## 零模型 PostgreSQL slice

`backend/app/ai_engine_v2/postgres_runtime.py` 新增 `PostgresTemplateRuntime`。它仅支持单证券名义报价的确定性模板，**不是整个V2工具/新闻/排名/风险执行器，也不是付费worker**。

```mermaid
flowchart LR
 A[所有者与同键登记] --> B[会话锁内路由/CAS与派发outbox]
 B --> C[worker原子领取/fence]
 C --> D[正式快照与packet摘要检查]
 D --> E[按as_of核验并渲染报价模板]
 E --> F[答案+证据+事件+终态同事务]
 F --> G[status/evidence/SSE统一验hash]
 G --> H[断线GET回放；零新生成]
```

- 规划与确认对象在登记事务内保存；异步旧答案提交不再写会话对象，避免覆盖较新的行业/公司请求。
- UUID映射固定：`run_id`为turn_requests主键；`turn_request_id=run_id`；`answer_id`为answer_commits中的持久UUID；`Idempotency-Key`是另一个独立UUID。context/fact/source别名仍是opaque引用，不能拿来当公开run UUID。
- `data_snapshots.packet_sha256`、`answer_commits.evidence_payload/evidence_sha256` 新增于SQL草案；回读验证包、正文、证据、owner/request/run/context绑定与模板复算。
- SSE公开事件按同一事务结果形成；done必须指向已提交答案，事件run与订阅run必须相符。GET仅读取归档，不调用供应商或模型。
- 提交故障不能留下孤立答案、answer_committed或done；失败状态明确保留。重复执行已经完成/已领取任务不会再次生成。
- 默认拒绝fixture。隔离测试显式允许fixture时，构造器检查本机私有Unix socket或固定CI隔离库；该开关不能从HTTP提交。测试数据保留fixture_only，不冒充真实供应商准入。
- 真实源授权/归档核验仍属于正式publisher适配，哈希是完整性证据，不是数据真值证书。本轮没有供应商样本或实时/收盘SLA验收。

### 死亡与恢复边界

两个真实worker进程的竞争已经验证，一份答案、一次事件序列。另一个真实进程在领取后退出，状态保持running且结果为空，同键恢复返回原run，不能盲重派；不会误显示完成。

**尚未实现进程死亡后的安全接管/恢复。** 需要外部死亡确认、原fence校验及明确重试资格后再设计，不按租约过期直接重跑。这里通过的是完成后回放及故障止损，不是完整任务自愈，也不是付费结算验收。

## 契约、测试与下一步

- 导出：`PYTHONPATH=backend backend/.venv/bin/python scripts/export_ai_engine_v2_contracts.py`。
- 单元：`PYTHONPATH=backend backend/.venv/bin/python -m pytest -q backend/tests/test_ai_engine_v2_foundation.py backend/tests/test_ai_engine_v2_review_regressions.py`。
- PG：同上追加 `backend/tests/test_ai_engine_v2_postgres.py`，仅显式隔离目标可运行；没有隔离库时skip不能计入通过。测试包括两个真实进程，但认证依赖与数据都是替代/合成，不能写成真实登录验收。
- UI：`npm --prefix frontend test`；审阅两条原红色回归保存在 `aiEngineV2.review-regressions.test.js`，追加竞态用例，不删除/放宽原正确断言。
- 正式发布门禁仍要求120条同候选实际应用trace；本轮仍未执行，不伪造全绿回执。

SQL仍是尚未注册生产Alembic的草案。已有原型库若要升级，必须编写保留数据的向前迁移；不得以DROP schema重建已有审计库。当前测试的schema删除仅发生在本轮临时合成数据库。

下一步：独立复验R01—R06与本slice；补正式数据适配、死亡恢复、付费预算/worker、目标浏览器及真实登录。合格后再扩场景和评估接入，不因本轮通过恢复财报/全文或扩大预算。
