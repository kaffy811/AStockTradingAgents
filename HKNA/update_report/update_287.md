目前完成的工作汇总：

已完成

1. **按suggest33修复六项审阅问题**
- R01：个股消息与风险测算不再被“存在证券对象”的报价概况分支吞掉；名称和有效指代分别验证消息、报价、PLAN_SIMULATION；新闻请求事件能力。
- R02：保留自然日/交易日数量、显式起止、涨跌方向和top_k；跌幅榜使用区间收益升序。日历口径独立metric，不能借交易日收益冒充自然日；不支持的槽位澄清，过期上下文不继承窗口。
- R03：证据准入与最终renderer共用point_in_time.py，校验交易日、计算窗口、任务区间、复权锚点、依赖快照可得时间；缺少依赖时间证明拒绝。未来官方日程独立planned_event_date，不把未来业务日期当已发生交易日。
- R04：公开run/answer使用规范UUID字符串；turn_request_id明确绑定DB run_id，Idempotency-Key独立。Python、DDL、Schema、OpenAPI、TS和事件cursor同步；ID只在提交时生成，读取不随机映射。
- R05：风险表单/快照修改立即清除旧数量；请求参数复制、generation和输入签名约束响应，编辑中、乱序和失败均不保留旧结果。
- R06：DSL/问题修改清除旧候选与确认；迟到parse/execute不覆盖新条件。同条件手动恢复保留key，新条件新key。

2. **补零模型的真实PG提交/回读闭环**
- 新增PostgresTemplateRuntime，仅支持指定快照、单证券名义报价的确定性模板；没有SDK或模型/供应商调用。
- 会话锁内保存路由/CAS与确认对象；异步旧答案不回写会话，较新行业/个股上下文不被覆盖。
- worker原子领取/fence；snapshot packet摘要、owner/request/run/context绑定检查；答案、证据归档、answer_committed/done和终态同事务提交。
- status/evidence/SSE统一验证保存的摘要与引用渲染，错误owner、跨run、错误hash和异常事件拒绝；GET只回读，不生成。
- SQL草案新增packet_sha256、route_plan、evidence_payload/evidence_sha256及worker领取字段，约束公开UUID映射。未注册为生产Alembic head，也未用于生产迁移；旧原型库需要保留数据的向前迁移，不可DROP重建审计库。

3. **扩大隔离回归并保留原审阅断言**
- 当前应用底座/审阅回归/隔离PG：70通过、0跳过，含10项真实本地PG测试。
- 两个真实独立worker进程只提交一份答案；另验证领取后进程退出不重新派发、结果为空且不伪造完成。
- 提交插入后故障注入完整回滚，无孤立答案或done；同键重放、HTTP GET恢复、跨账号/跨run和hash拒绝通过。
- 原参考合同34通过，保持为独立参考检查，不用它代替本轮runtime验收。
- 前端定向19通过，包含审阅的2条原红色回归；前端全量1045通过/108文件；生产构建通过，既有chunk提示保留。
- 缺120条应用回执的发布门禁仍返回失败，本轮实际120条应用执行为0。

4. **边界与未完成项**
- 测试使用合成fixture、真实本机PG和注入认证依赖；不是生产账号/真实Google登录、真实供应商、目标浏览器或真实付费预算验收。
- fixture保留fixture_only，仅隔离数据库构造器可显式允许；默认拒绝，不从HTTP获得fixture准入。哈希只验证完整性，不证明供应商数据真实完整。
- worker领取后死亡会保留running和fence，目前没有自动安全接管；通过的是故障止损及完成后的只读恢复，不宣称完整任务自愈。
- 当前runtime只覆盖零模型报价，不是全部新闻/行业排名/风险工具执行器；真实主数据、正式归档/权限、日历/时效SLA、付费worker/预算、完整120条和G3仍待验。
- 未注册现有main/router，未替换现有前端入口，未连接/部署生产、未调用模型/行情源、未续期或扩大预算。既有工作区其他改动保留；尚未冻结发布候选。

5. **交付与证据**
- 修复说明：docs/implementation/ai-engine-v2/r33-remediation.md。
- 核心实现：backend/app/ai_engine_v2/point_in_time.py、router.py、postgres_runtime.py、streaming.py、api.py及相关契约。
- 正式回归：test_ai_engine_v2_review_regressions.py、test_ai_engine_v2_postgres.py、aiEngineV2.review-regressions.test.js；原审阅证据不覆盖。
- Schema导出脚本：scripts/export_ai_engine_v2_contracts.py；CI已纳入新增测试，但未远程执行GitHub Actions。
- 日志、范围哈希与验收结果：HKNA/update_report/assets/ai-engine-v2-r33-remediation-20261124/。

---
下一步：你需要操作

第一步：按r33-remediation.md独立复验六项原反例及新PG slice；不直接接生产。
第二步：补正式来源、日历/时效、权限、worker死亡确认与安全接管，再接付费预算和更多场景；保持财报/全文及未批准能力各自准入。
第三步：冻结同一候选后执行120条应用、真实登录、目标浏览器、负载/回切及交易日观察；材料齐全后再评估灰度。
