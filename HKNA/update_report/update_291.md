目前完成的工作汇总：

已完成

1. suggest35 / R35-01：统一登记、领取及写事务清理。
- 新增backend/app/ai_engine_v2/transactions.py::write_transaction，独立管理session和transaction退出；事务提交后回调抛异常时，session仍关闭。
- PostgresAdmissionStore.accept、PostgresTemplateRuntime._claim、最终答案提交、失败记录四个写入口统一使用该helper。四个短事务统一3秒边界；失败记录分支本轮也纳入该局部超时。
- 资源清理不吞异常、不重置已提交run/上下文revision/fence、不删除已提交数据、不自动重派或重试。提交后异常需按原key/run回读确认。
- R34-01已由suggest35独立关闭，本轮未改其只读一致快照实现。无DDL、公开API、Schema或事件结构改动。

2. 固化两项原反例与扩展资源回归。
- 原始独立探针修复前3通过/2失败，登记与领取各占用1条连接；修复后原样5通过，两条资源探针均为0占用。原探针未改，不与正式测试重复加算。
- 新增backend/tests/test_ai_engine_v2_write_cleanup.py共9项真实隔离PG：两个提交后异常与持久恢复断言、两个正常/重复请求、四个提交前异常或取消及回滚、一项失败记录提交后异常。
- 已提交登记保留同一run、单份dispatch及revision；领取后的running/token/status保留，重复领取/process拒绝再次执行。提交前中断不留孤立状态或事件，确认回滚后可显式再执行。
- 失败记录分支已实际注入：failed和唯一失败事件持久化，答案仍为零，fence保持，同键不新增派发。不是仅静态审计。

3. 测试、CI与工件。
- 后端90通过、0跳过、无警告（原81+新增9，其中30项真实本机隔离PG，保留原双进程worker、提交回滚、同键恢复、权限/hash及一致读取保护）。
- 参考合同另34通过，后端及参考去重合计124项；原样探针5项与此重叠，未额外增加通过总数。
- CI加入新测试文件，连接回收SAWarning及未处理异常警告均升为错误；本机最终使用相同警告策略。
- 11份JSON Schema与OpenAPI共12/12一致，未覆盖导出。前端本轮未修改/未重跑，1045项及构建仅为此前基线。
- 缺120条应用回执的发布门禁实跑exit1；本轮真实应用执行仍为0。
- 工件目录：HKNA/update_report/assets/ai-engine-v2-r35-remediation-20261124/，含前后原探针、90项最终日志、34项参考、复跑脚本、合同/门禁回执、40份源摘要与verification.json。源摘要不是正式冻结候选。
- 实现说明：docs/implementation/ai-engine-v2/r35-write-cleanup.md，README已补入口。
- 全部数据库为本机新建私有Unix socket、合成账号/快照，临时服务已停止。未访问生产、部署、调用模型或供应商、修改预算/开关。回调异常是本机故障注入，不扩大解释成真实网络ACK、数据库中断或付费结算全部通过。

---
下一步：你需要操作

第一步：独立复验R35-01。已有本机隔离PG运行包时，在仓库根目录执行以下命令；脚本只建临时私有数据库，不接受生产URL：

```bash
bash HKNA/update_report/assets/ai-engine-v2-r35-remediation-20261124/run-local-postgres.sh
```

第二步：原样独立5项探针的复跑命令如下；仍须配合上述90项及持久状态检查，不以无warning代替连接归还断言：

```bash
python3 HKNA/update_report/assets/ai-engine-v2-r35-review-20261124/run_independent_regressions.py
```

第三步：专项通过后继续正式来源/权限/归档适配、worker死亡确认和安全接管，再冻结同一候选完成120条应用、真实登录/浏览器、负载、回切及交易日观察。V2仍不接生产；死亡止损不等于自动恢复，不恢复财报/全文或扩大付费调用。
