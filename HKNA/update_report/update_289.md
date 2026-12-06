目前完成的工作汇总：

已完成

1. suggest34 / R34-01：并发读取使用一致的短事务快照。
- postgres_runtime.py新增_read_snapshot，事务内设置REPEATABLE READ及READ ONLY，覆盖status/evidence和每轮SSE的turn、answer、packet、outbox/last_seq。
- 保留owner/run/request/context/hash/模板复算及事件序号检查；不吞异常或把实际损坏改成running。
- 本轮读取完即结束事务并释放连接，再yield或sleep。提交前、提交后、查询之间提交均有正式测试；SSE恢复只回读原run，不重新生成。
- 不改变全局/连接池默认隔离级别，无DDL、HTTP或事件合同变更。

2. 加固提交后异常的会话清理。
- 首次81项通过时出现连接回收警告；追加断言确认既有after_commit异常注入仍占用1条连接。该诊断失败日志保留。
- 最终写事务独立管理session与transaction退出，事务提交后抛错也关闭session。原成功答案保留，新增严格检查succeeded、1份答案、1条done及连接占用归零。
- 仅验证隔离故障注入，不宣称真实网络ACK或付费结算故障已验收。

3. 固化测试、CI与交付材料。
- 新增backend/tests/test_ai_engine_v2_consistent_reads.py，共11项真实隔离PG回归；原两个失败时序转绿，另含证据/cursor一致、只读隔离恢复、取消、SSE连接释放及错误事件/序号拒绝。
- 最终后端81通过、0跳过（原70+新增11，其中21项使用真实本机隔离PG，包含原双独立worker进程）。将连接回收及未处理异常警告升为错误，最终无警告。
- 参考契约另34通过；后端及参考去重合计115项。11份Schema与OpenAPI共12/12一致，未覆盖导出文件。
- CI显式加入新回归。前端本轮无修改、未重跑，1045项及构建属于suggest34原独立复验基线，不计为本轮执行。
- 120条实际应用仍为0，缺回执门禁实跑exit1，继续阻断发布。
- 工件目录：HKNA/update_report/assets/ai-engine-v2-r34-remediation-20261124/。包含修复前2失败/1通过、初次警告、连接诊断失败、最终日志、复跑脚本、12份合同比较、门禁回执、37份文件摘要及verification.json。
- 实现说明：docs/implementation/ai-engine-v2/r34-consistent-reads.md；README已添加入口。摘要只标识本机受检文件，未冻结为正式发布候选。
- 私有Unix socket、合成账号/快照，临时PG/Redis按脚本退出清理；未访问生产、部署、调用模型/供应商、调整预算或线上开关。

---
下一步：你需要操作

第一步：独立复验R34-01和原70项保护；可在本机已有隔离PG运行包的条件下执行本报告工件目录的run-local-postgres.sh。该脚本新建临时私有数据库，不接受生产URL。核对最终日志、源摘要与代码一致。

```bash
bash HKNA/update_report/assets/ai-engine-v2-r34-remediation-20261124/run-local-postgres.sh
```

第二步：修复通过独立复验后，再推进正式来源/权限适配与worker死亡确认、安全接管；当前领取后死亡仍停在原running/fence，未实现自动恢复，不放宽既有门槛。

第三步：冻结同一候选后，完成120条真实应用、真实登录/目标浏览器、负载、回切及交易日观察，再评估生产接入。本轮保持V2不接生产，未恢复财报、全文或扩大付费调用。
