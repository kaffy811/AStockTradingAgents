# HKNA Engineering Suggestion Report 34

盘晓A股AI Engine V2 / suggest33修复复验。日期：2026-11-24（America/New_York）。

**结论：原R01—R06的既定反例在本轮范围内通过；零模型报价已具备隔离数据库提交与回读能力。新增发现1项P1：并发读写缺少一致读取快照，在两个合法时序下误报答案完整性失败。当前仍不适合接生产。**

## 1. Review scope

审阅新`point_in_time.py`、`postgres_runtime.py`及更新后的路由、合同、PG登记、SSE/API、前端风险与筛选组件；核对SQL、Schema、OpenAPI、夹具和回归。共登记36个源文件摘要，见`assets/ai-engine-v2-r34-review-20261124/reviewed-source-sha256.json`。

核对update_287和`docs/implementation/ai-engine-v2/r33-remediation.md`的交付边界。V2仍未注册到现有生产main/导航/Chat，本轮也没有替换这些入口。工作区新文件未冻结为正式发布候选；摘要仅标识本次审阅内容。

## 2. Current architecture snapshot

```mermaid
flowchart LR
 A[认证与幂等登记] --> B[会话锁内路由及CAS]
 B --> C[派发outbox与worker领取]
 C --> D[快照摘要/PIT/模板核验]
 D --> E[答案/证据/公开事件/终态同事务]
 E --> F[status/evidence/GET与SSE回读]
 F --> G[发现：读侧多条SELECT未固定同一快照]
```

正式主数据、来源授权、真实归档、时效SLA、付费预算/worker和worker死亡安全接管仍是明确的未完成项，本报告不把已披露缺口重新包装为新发现。

## 3. What is working well

### suggest33原问题关闭情况

| 原项 | 本轮复验结论 | 实际证据与范围 |
| --- | --- | --- |
| R01消息/风险被报价吞掉 | 通过原反例 | 名称/指代的消息、报价、模拟任务分开，事件能力和主体正确；不代表所有自然语言通过 |
| R02排名槽位 | 通过原反例 | 自然日/交易日、涨跌方向、前3/10、明确起止、非法/过期上下文有回归；真正行情排名执行器仍待接 |
| R03证据PIT | 通过原反例 | 准入和renderer复用校验，未来交易日/窗口/依赖/锚点被拒，未来日程语义分开；不等于供应商事实获验 |
| R04 UUID与回读 | 通过顺序与双worker场景 | 持久UUID贯通PG答案、证据、SSE和GET，跨账号/跨run/hash检查通过；并发读取的新问题另列 |
| R05风险旧数量 | 通过原红色回归及新增竞态 | 输入/快照失效，迟到/乱序和二次失败不覆盖当前情景 |
| R06筛选旧候选 | 通过原红色回归及新增竞态 | 变更清除旧结果/确认，迟到响应拒绝；同条件恢复保留key、新条件新key |

- 真实独立worker竞争只提交一份答案，插入后但提交前故障能完整回滚，未见孤立答案/done。
- worker领取后退出保留running/fence、不盲目重派。该止损行为正确，但不等于已经实现自动接管。
- 11份JSON Schema与1份OpenAPI逐项对照运行类生成结果，12份均一致；未为了校验而覆盖导出文件。
- 一项新增“数据库提交后抛出确认异常”的隔离注入检查通过：最终仍succeeded、答案1份、done1条；不能据此宣称真实网络ACK丢失或付费结算全部通过。

## 4. Key risks

### R34-01 [P1] 回读跨越合法提交，误判成答案损坏

**位置A**：`backend/app/ai_engine_v2/postgres_runtime.py:172—177`及`:204—207`。

`_verified()`先取turn，再单独取answer；`status()`随后又单独取最大事件序号。当前会话实测隔离级别为`read committed`，`self.sessions()`的事务边界没有把这些SELECT固定成同一读取快照。

已复现的合法顺序：

1. worker已领取，turn为running，正在最终提交事务中。
2. 读侧`_owned()`读取running。
3. worker正常提交答案、事件和succeeded，完整事务成功。
4. 读侧下一条SELECT读到新answer；仍拿旧running判断，抛`ANSWER_STATUS_INTEGRITY_FAILURE`。

worker最终数据完全一致，另开正常读取可得到succeeded与正确答案；不是数据实际损坏。状态HTTP路径会映射为503，证据查询也共享同一验证路径。

**位置B**：同文件`:223—229`。

另一合法顺序：`_verified()`读到running/无answer后，worker提交；随后outbox SELECT已经读到新的answer_committed。代码将新事件与旧的`answer=None`比较，抛`EVENT_ANSWER_INTEGRITY_FAILURE`。已开始的SSE会异常断流，不能把迭代器内的503异常误写成HTTP必然返回503。

**复现强度**：用asyncio事件在两条读取语句之间安排提交；未替换SQL返回值、未修改数据库隔离级别、未修改生产源码、未制造坏hash。两个worker提交均返回成功，事后正常读取均验证为succeeded且有答案。两项期望正确行为的独立回归均失败。

**影响**：顺序的“先process结束、再GET”测试会全绿，但真实用户恰好在生成结束时轮询或重连会看到偶发错误。这个问题发生在正常提交路径，不能归入已披露的worker死亡待接管问题。

**修复建议**：为每次status/evidence读取和每轮SSE轮询建立一致、短事务快照，覆盖turn、answer、相关packet及本轮outbox/last_seq。可使用显式只读REPEATABLE READ，或能证明一致性的联合读取/短锁方案。SSE读完一批即结束事务，再向客户端yield/等待；不要把锁或读事务跨网络输出、sleep、模型/供应商I/O长期持有。

不应通过吞掉所有完整性错误、把hash失败改成running，或取消答案校验来“修复”。实际跨账号、跨run、错hash、错误事件和序号缺口仍须拒绝。

**关闭标准**：

- 当前两个合法提交交错回归转绿；读侧只能返回一致的running/无答案，或succeeded/已验证答案，不能组合新旧版本。
- GET的result、answer_id、last_seq来自同一逻辑读取快照；SSE正常最终送达一次answer_committed/done，恢复不重新生成。
- 测试至少覆盖提交前、提交后、两条读语句之间提交；禁止仅将所有读取挪到worker结束后。
- 双worker、提交前回滚、同键恢复、旧上下文不覆盖、跨账号/跨run/hash拒绝保持通过。

## 5. Module acceptance review

| 模块 | 当前状态 | 后续 |
| --- | --- | --- |
| 共享PIT与原路由反例 | 本轮范围通过 | 正式数据/日历及更完整语义验收另做 |
| PG登记、单写提交、UUID映射 | 隔离场景通过 | 仍只覆盖零模型报价slice |
| status/evidence/SSE回读 | 部分通过 | 关闭R34-01的正常提交并发读取问题 |
| worker领取与死亡止损 | 已测止损通过 | 安全接管未实现，不降低原门槛 |
| 风险/筛选组件 | 原反例及扩展竞态通过 | 仍未正式挂页，目标浏览器和正式规则/数据未验 |
| 来源、权限、预算与付费worker | 尚未接通 | Protocol/fixture不作为真实能力验收 |
| 发布门禁 | 缺材料正确阻断 | 120条真实应用回执仍为0 |

## 6. Hardest module right now

写侧已经有原子提交，但读侧验证把多条SELECT当作同一版本，成为当前闭环最具体的瓶颈。先让正常并发提交与读取保持一致，再继续设计死亡确认和接管；不要同时开放更多场景来掩盖这个稳定性问题。

## 7. Priority

- P0发布边界：维持V2不接生产，现有线上能力与预算保持；这不是新增代码缺陷。
- P1：修复R34-01，一致读取覆盖状态、证据、SSE事件与cursor。其两个失败场景是同一根因，不重复计为两项问题。
- P2：按既定计划继续正式来源/权限、worker死亡恢复、120条应用与真实浏览器材料；这些是尚待完成的交付，不声称本轮通过。

## 8. Recommended next step

把本轮`transaction_regressions.py`中的两个并发读回归纳入正式测试，先实现短事务一致快照读取。修复后先复跑两项反例和原70项，再扩展恢复、正式数据适配和同候选120条验收。无需为此调用模型或供应商。

## 9. Appendix

### 独立验证结果

- 原底座/修复/隔离PG：**70 passed，0 skipped**，包含10项真实本机PG测试及真实独立worker进程。
- 参考契约：34 passed；与非PG单元一起跑为94 passed。不能把重复跑的单元再加算，相关后端与参考去重为104项。
- 前端：**1045 passed / 108 files**；构建通过，既有chunk提示保留。
- 新增事务审阅探针：**2 failed、1 passed**。两项失败对应R34-01；一项提交后异常注入保留成功数据。初次探针出现过一条连接回收警告，追加记录隔离级别及事后状态的复验未再出现；未据此认定新业务缺陷。
- 导出契约比较：12/12一致。缺120条observations的发布检查实际exit1，本轮120条执行仍为0。
- 所有PG均使用本轮独立临时目录、合成账号、私有Unix socket，TCP监听关闭，结束已停止；临时审阅测试已移出应用目录。
- 没有应用代码修复、生产连接、部署、模型/供应商调用、预算或线上开关变更。
- 没有真实Google登录、浏览器像素、全仓TS静态、正式来源/预算或两交易日验收。

### 证据位置

`HKNA/update_report/assets/ai-engine-v2-r34-review-20261124/`

- `transaction_regressions.py`：期望正确行为的3项PG探针。
- `transaction-regressions-final.log`：最终失败/通过及实际read committed、事后成功状态。
- `transaction-regressions-initial.log`：首次探针原始结果，保留不覆盖。
- `baseline-isolated-postgres.log`、`unit-and-reference.log`、`frontend-full.log`、`frontend-build.log`。
- `export-contract-check.json`、`release-gate-missing-evidence.json`、`reviewed-source-sha256.json`。
- `isolated_probe_database.py`、`run_transaction_regressions.py`：本机复跑材料，依赖现有本机PG运行包；不接受生产URL。

原回归复跑：

```bash
PYTHONPATH=backend backend/.venv/bin/python -m pytest -q backend/tests/test_ai_engine_v2_foundation.py backend/tests/test_ai_engine_v2_review_regressions.py docs/ai-engine-v2/reference/test_contracts.py
```

新事务探针需复制到唯一临时`backend/tests/test_ai_engine_v2_r34_review_temp.py`并使用本轮隔离库；运行后移除该副本，不能覆盖原测试。对应脚本和完整日志已归档。开发修复后应把失败断言纳入正式测试，不删断言或仅检查连接没有抛错。
