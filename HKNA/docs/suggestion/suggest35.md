# HKNA Engineering Suggestion Report 35

盘晓A股AI Engine V2 / update_289专项复验。日期：2026-11-24（America/New_York）。

**结论：suggest34 / R34-01一致读取修复通过本轮独立复验，原两项并发读取错误不再复现。另新增1项P2资源清理残留，涉及登记与领取两个写事务入口；不将它重复计为R34-01未修好。整体V2仍未满足生产接入条件。**

## 1. Review scope

审阅`postgres_runtime.py`的一致快照与写会话清理变更、`test_ai_engine_v2_consistent_reads.py`全部11项、新测试与旧反例的关系，并复跑原底座/PG/路由/PIT/合同回归。源摘要覆盖22份后端/测试/DDL文件；额外核对14份此前审阅的前端文件摘要未变。

本轮未修改现有应用实现、接入生产、变更开关、扩大预算或调用模型/供应商。没有将本机源码摘要当作正式发布候选。

## 2. Current architecture snapshot

```mermaid
flowchart LR
 A[登记/会话CAS] --> B[worker领取]
 B --> C[零模型报价核验与渲染]
 C --> D[答案/证据/事件/终态同事务]
 D --> E[每次回读：短只读REPEATABLE READ]
 E --> F[释放会话及连接]
 F --> G[返回状态/证据 或 发送SSE]
 G -->|下一轮读取| E
```

status/evidence/SSE通过`_read_snapshot()`读取turn、answer、packet及事件/cursor；发送和等待在事务作用域之外。写侧最终提交已将Session关闭与事务退出分开；登记和领取尚沿用原组合上下文。

## 3. What is working well

- 原始独立探针的3项测试全通过，未改其成功断言：状态交错读不再误报损坏；SSE按同run交付并结束；提交后确认异常仍保留succeeded、1份答案和1条done。
- 新正式11项测试没有把并发读挪到worker结束后。测试仍强制在两条读取之间提交，明确检查旧快照返回running/空答案/seq1，下一快照返回完整已提交结果。
- 证据查询交错提交返回准确的待提交状态，随后可回读归档；cursor不会领先本轮答案快照。
- 实测事务内为REPEATABLE READ且READ ONLY；写入拒绝。事务结束后同池默认仍为READ COMMITTED和可写，未污染全局配置。
- SSE yield、轮询sleep和取消路径均检查连接池占用归零；取消中的读事务也可归还连接。
- 错误owner/run/hash、异常事件、事件序号缺口等原保护继续通过，没有通过吞异常或放松校验掩盖竞态。
- 最终答案提交后的异常清理有独立零连接占用断言，原警告在该路径已关闭。

## 4. Key risks

### R35-01 [P2] 登记与领取事务的提交后异常仍会留下占用连接

已确认位置：

- `backend/app/ai_engine_v2/turn_store.py:39`，`PostgresAdmissionStore.accept()`。
- `backend/app/ai_engine_v2/postgres_runtime.py:101`，`_claim()`。

两处仍使用`async with ... sessions.begin() as db`。最终答案提交则已改为独立Session与Transaction上下文（同文件164行），异常清理范围没有覆盖这些相邻入口。

**复现方式**：在本机合成数据库，创建继承现有AsyncSession的测试类，仅安装一次`after_commit`异常回调；分别执行登记与领取。没有伪造SQL返回、改写受检实现或手改答案。每次抛异常后，共享连接池`checkedout()`均为1，正确期望应为0，两项回归均失败。

测试在失败断言之后显式关闭捕获的会话，确认池回到0，避免留下实际连接或将垃圾回收警告作为唯一证据。因而“最终没有warning”不能代替连接池归还断言。

**影响与限制**：在此提交后回调异常条件下，重复发生可消耗连接池容量，后续登记/worker领取可能等待或超时。本轮是与既有提交后异常测试同类的本机故障注入，不代表证明线上已发生连接耗尽，也不代表真实网络ACK丢失、数据库中断等故障均已覆盖。V2仍未挂生产；本项为P2，原R34-01专项仍判通过。

**建议修复**：登记、领取采用显式独立的Session生命周期（或统一写事务helper），保证Transaction退出抛错后Session仍关闭；沿用最终提交的清理方式并补入正式回归。失败记录分支也采用同类组合上下文，建议一并审计，但本轮没有将未执行的该分支写成已确认缺陷。

不得因为本项修复而删除已提交登记/领取、重置fence、重派worker或自动重发付费请求。异常后的持久状态确认、幂等恢复及死亡安全接管是另一层责任。

**关闭标准**：

1. 登记与领取的提交后异常测试不再留占用连接；异常、取消和正常路径均有池归零断言。
2. 已完成的登记或领取状态不被清理代码误回滚、重复登记或重复派发。
3. 原81项、原始三项独立探针、同键恢复、双worker、hash/权限和读取快照回归继续通过。

## 5. Module acceptance review

| 模块 | 结论 | 边界 |
| --- | --- | --- |
| R34-01一致读取 | 专项通过 | 仅当前零模型报价slice及已执行隔离场景 |
| SSE连接生命周期 | 已测路径通过 | 不等于完整公网断网/代理/真实登录验收 |
| 最终答案提交后清理 | 专项通过 | 原异常及连接归还断言通过 |
| 登记/领取异常清理 | 存在P2残留 | R35-01，两入口同一根因 |
| 主体/权限/hash/序号保护 | 原回归通过 | 正式来源授权适配仍未完成 |
| worker死亡后自动接管 | 尚未实现 | 本轮不重新计为新发现 |
| 全场景/正式数据/发布 | 未完成 | 120条应用仍为0，V2不接生产 |

## 6. Hardest module right now

一致回读的具体竞态已关闭。下一阶段主要困难转为正式来源/权限准入与worker死亡后的状态确认及安全接管；连接生命周期应先统一，避免在更多事务分支重复出现同类异常清理遗漏。不要将止损不重派等同于任务可以自动恢复。

## 7. Priority

- P0发布边界：维持V2不接生产，真实来源/权限、120条同候选应用及其余发布门槛不降低。
- P1：本轮未新增P1，R34-01在本轮覆盖范围内关闭。
- P2：修复R35-01的登记/领取清理，补齐对应持久状态与连接断言；其它故障类别按既定接管方案逐项验。

## 8. Recommended next step

将登记、领取和最终提交的Session清理统一，纳入本轮两项资源回归。然后继续正式数据适配及安全接管，冻结候选执行120条应用与真实登录/浏览器/负载/回切/交易日观察；无需通过开放模型或扩大预算来修本项问题。

## 9. Appendix

### 独立执行结果

- 原底座/修复/PG：**81 passed，0 skipped，无警告**，包含21项真实隔离PG及原双worker进程；SAWarning及未处理异常警告已提升为错误。
- 参考合同：**34 passed**；与上项去重合计115项，不叠加重复执行次数。
- 新独立探针：**3 passed / 2 failed**。前3项来自上一轮原始事务探针并通过；后2项为新增登记/领取清理期望失败，不能计为全部通过。
- 11份JSON Schema+1份OpenAPI：12/12匹配，无源文件重写。
- 前端本轮不重跑；14份已审阅前端文件摘要与suggest34一致，1045项与构建仍只作为之前基线。
- 缺120条observations的发布门禁实际exit1；本轮120条应用仍未执行。
- 所有PG使用本轮唯一临时目录、私有Unix socket、合成账号/快照，TCP监听关闭，已停止。故障探针显式归还占用连接，临时测试副本已从应用目录移除。
- 没有应用修复、生产访问、模型/供应商调用、部署或预算/开关变更。

### 交付位置

`HKNA/update_report/assets/ai-engine-v2-r35-review-20261124/`

- `baseline-81-isolated-pg.log`、`reference-34.log`。
- `independent_regressions.py`、`independent-probes.log`、`run_independent_regressions.py`、`isolated_probe_database.py`。
- `reviewed-source-sha256.json`、`frontend-unchanged.json`、`contract-check.json`、`release-gate.json`、`review-verification.json`。
- `run_baseline_pg.py`为本机81项独立复跑材料，依赖现有临时PG运行包；不接受生产URL。

独立探针本机复跑：

```bash
python3 HKNA/update_report/assets/ai-engine-v2-r35-review-20261124/run_independent_regressions.py
```

该脚本创建另一份本机私有数据库，仅复制唯一临时测试副本，结束删除副本并停止数据库；目前预期记录3通过/2失败，属于缺陷复现而非正式应用验收。原回归和原始审阅证据保留不覆盖。
