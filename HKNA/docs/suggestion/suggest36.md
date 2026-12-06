# HKNA Engineering Suggestion Report 36

盘晓A股AI Engine V2 / update_291事务清理独立复验。日期：2026-11-24（America/New_York）。

**结论：suggest35 / R35-01专项通过，可关闭该P2。原始5项探针全部通过，登记和领取提交后异常的连接占用均为0；已提交的run/revision/fence保持。原R34-01一致读取保护未回归。本轮范围内未发现新增可确认缺陷。整体V2仍未达到生产接入条件。**

## 1. Review scope

审阅`transactions.py::write_transaction`及四个接入点：登记、领取、最终答案提交、失败记录；核对`test_ai_engine_v2_write_cleanup.py`全部9项，以及update_291和`r35-write-cleanup.md`中的范围声明。

执行原始5项独立探针，使用上一轮审阅文件的逐字节副本，没有删除断言。执行90项后端和34项参考合同，检查Schema/OpenAPI及源摘要。审阅快照登记24份后端/测试/DDL文件，另确认14份此前已审前端文件未变。本机源码摘要不等于正式发布候选。

## 2. Current architecture snapshot

```mermaid
flowchart LR
 A[登记/会话CAS] --> B[worker领取/fence]
 B --> C[零模型报价核验]
 C --> D[答案/证据/事件同事务提交]
 A -.-> W[统一write_transaction]
 B -.-> W
 D -.-> W
 E[失败记录] -.-> W
 D --> R[短只读一致快照回读]
 R --> S[关闭会话后返回/SSE]
```

统一helper独立管理Session与Transaction退出：事务结束发生异常时，会话仍关闭；事务清理不承担自动重试或worker重派。源、模型及前端正式业务接入保持原边界。

## 3. What is working well

### R35-01关闭依据

- 原两个资源反例无需改变断言即通过，`admission`及`claim`异常后的`checkedout`均为0，检查发生于测试防御性清理之前。
- 登记提交后异常保留同run、幂等key、单份dispatch和revision；同键回读不再创建新任务。
- 领取提交后异常保留running、原token和status事件；再次领取/process不会重新执行。
- 提交前普通异常及取消均有真实INSERT后的回滚检查，不留孤立状态/事件；确认回滚后的显式新尝试可成功。
- 失败记录入口已实际覆盖提交后异常：failed及唯一失败事件持久，答案为0，原fence保留，同键不新增派发。
- 最终答案提交后的确认异常仍保留成功答案与done，连接归还；原三个独立事务探针也继续通过。
- R34-01只读快照和SSE连接释放测试仍在90项中通过，未通过取消校验或吞掉真实完整性错误来修复资源问题。

## 4. Key risks

本轮受检改动未发现新增可确认缺陷，R35-01不再保留为未决。

剩余限制属于已披露的项目范围，不计为本轮新问题：

1. 当前runtime仍是单证券零模型报价的隔离slice，正式主数据/来源/权限/归档及时效准入未验收。
2. worker领取后死亡仍停在running/fence；安全确认与接管尚未完成，不能将不重派的止损行为写成已自愈。
3. 120条真实应用验收、真实登录/目标浏览器、负载、回切与交易日观察未完成，门禁继续失败。
4. 本轮故障来自本机提交回调注入和提交前中断，不代表真实网络ACK丢失、数据库不可用、长时间连接恢复或付费结算已经验证。
5. helper的3秒是局部协作式超时边界，不是整个worker、模型请求或系统SLA的验收结论。供应商调用、SSE等待不得移入短事务。

本轮不因连接问题已关闭而重新开启财报/全文、模型或生产入口，也不扩大预算。

## 5. Module acceptance review

| 模块 | 本轮结论 | 证据范围 |
| --- | --- | --- |
| 登记/领取异常清理 | 专项通过 | 原两反例+正常、取消、回滚与持久恢复 |
| 最终提交/失败记录清理 | 已测路径通过 | 成功/失败各自持久状态、事件、连接归还 |
| 状态/证据/SSE一致读取 | 原保护保持通过 | 原并发交错、cursor、权限/hash及连接生命周期 |
| 幂等与双worker | 原保护保持通过 | 隔离PG+真实独立进程，非正式生产worker |
| 正式来源与安全接管 | 待实现/验收 | 不以本轮局部通过替代 |
| 发布与120条应用 | 未通过完整验收 | 缺回执门禁仍exit1 |

## 6. Hardest module right now

已知局部事务和读取缺陷已关闭。下一瓶颈是把零模型slice接到真实、受授权且可追溯的来源，以及设计worker死亡后的安全状态确认。应转入这两个集成任务，不继续用局部测试数量替代真实数据与恢复能力验收。

## 7. Priority

- P0集成：完成正式来源/权限/归档/时间准入，冻结数据范围与适配契约。
- P1恢复：按阶段、fence和持久结果设计死亡确认及安全接管，保留未知状态、不盲重派。
- 后续发布：同候选120条应用、真实登录/浏览器、负载、回切、交易日材料齐备后再评估生产。
- 本轮新增缺陷：0；R35-01关闭，R34-01保持关闭。该结论仅限审阅和执行范围。

## 8. Recommended next step

建议项目从本轮局部修复阶段进入正式数据适配与恢复验收阶段。先固定只读数据来源与准入合同、实现worker死亡判定及恢复状态机，再冻结候选执行120条真实应用；本次不建议直接挂生产或开放付费通道。

## 9. Appendix

### 本轮独立执行

- 后端：**90 passed，0 skipped，无警告**；连接回收及未处理异常警告提升为错误，包含30项真实隔离PG及原双进程worker回归。
- 参考合同：**34 passed**；去重基线合计124项。
- 原始探针：**5 passed，无警告**。与正式回归重叠，不另加到124项。
- 原始探针文件SHA256：`e137c609ed71251abb55d51e90d18793dfcde38e46748849c0ea079cb8c49e9c`；本轮副本与上一轮逐字节一致。
- Schema/OpenAPI：12/12一致，未重写导出文件。
- 前端：14份此前审阅源摘要未变，本轮不重跑，1045项与构建仅为此前基线。
- 缺120条observations的发布检查实际exit1；本轮120条真实应用仍为0。
- PG使用本轮两份唯一临时目录、私有Unix socket与合成账号/快照，TCP关闭；测试结束已停止，临时测试副本已移除。
- 没有受检应用修复、生产访问、部署、模型/供应商调用或预算/开关变更。

### 工件

`HKNA/update_report/assets/ai-engine-v2-r36-review-20261124/`

- `baseline-90.log`、`reference-34.log`、`original-five-probes.log`。
- `original_five_probes.py`、`run_original_probes.py`、`isolated_probe_database.py`、`run_baseline_pg.py`。
- `reviewed-source-sha256.json`、`frontend-unchanged.json`、`contract-check.json`、`release-gate.json`、`review-verification.json`。

本机原始探针复跑（依赖现有本机隔离PG运行包，不接受生产URL）：

```bash
python3 HKNA/update_report/assets/ai-engine-v2-r36-review-20261124/run_original_probes.py
```

该脚本创建独立临时库、复制唯一临时测试副本并在结束后移除，最后停止数据库。不能将本机合成认证或fixture结果改写为真实生产登录/来源验收。
