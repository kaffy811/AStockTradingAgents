# HKNA Engineering Suggestion Report 38

盘晓 A 股 AI Engine V2 / update_297 收盘数据包及私有应用接线独立审阅。日期：2026-11-24（America/New_York）。

**结论：新增接线部分通过。正常链路与原保护回归通过；独立反例发现 1 项 P2 回放元数据绑定缺口 R38-01，建议修复后关闭本轮新增接线验收。正式来源、生产登录和 120 条应用未验收，V2 继续不接生产。**

## 1. Review scope

检查 `source_packets.py`、`source_application.py`，以及 runtime、时间契约、Guard、共享证据检查、来源行验证时间的改动。追读来源准入、原件归档、数据库约束、Chat API/SSE 和新增 16 项回归；核对主入口未挂载私有切片。

本轮使用新的本机私有 PostgreSQL，真实事务/进程与合成认证、供应商响应和协议文件。没有生产访问或真实供应商/模型请求，没有将开发的服务器回执当成本轮现场复测。固定 43 份受检源摘要，结束未变，开发交付清单也未漂移；这不是冻结生产候选。

## 2. Current architecture snapshot

```mermaid
flowchart LR
 A[归档来源适配] --> B[owner绑定收盘数据包与事实许可]
 B --> C[不可变快照及串行修订号]
 C --> D[轮次登记与唯一outbox]
 D --> E[worker重验原件]
 E --> F[受控收盘模板与部分回答]
 F --> G[答案/证据/事件同事务提交]
 G --> H[一致快照及来源回读]
 H --> I[JSON/SSE/证据]
```

新增私有工厂复用原 runtime 和调度权威；HTTP 不执行 worker，不回落旧调度或调用模型。未知来源时点使用受限 `observed_close` 契约，不冒充供应商发布时间。尚未交付其他业务任务的完整接线。

## 3. What is working well

- 后端 **152 项**、参考合同 **34 项**独立复跑通过；原审阅 10 项探针逐字节复制重跑通过。
- 同输入并发复用快照，写入前已准入原件，短事务分配修订号，读取原件不持数据库连接。
- 生成及回读均要求明确来源适配器，重建数据包，核对 owner、正文事实、受控上下文及来源；不能仅改数值和摘要绕过原件校验。
- 正常路径固定输出 unknown freshness、unknown trading status、partial 和 disabled model；模板明确收盘记录不能作实时价格。
- 共享时间检查和 Guard 限制未知来源时间的适用指标与模板，未放开原有事实的默认来源时间要求。
- 本轮新增正向反例 2 项通过：快照准备后、worker 前丢失原始响应，不提交答案或金融事件；不同截止时点具有不同快照 ID 和递增修订号。

## 4. Key risks

### R38-01 / P2：回放未把交付元数据与已核验数据包绑定

位置：`backend/app/ai_engine_v2/postgres_runtime.py:266`～271 的 `_verified()` 最终校验。

当前检查正文模板、proposal hash、model state、outcome 数量及其终态，却没有把 `AnswerEnvelope.freshness/session_state/completeness/coverage/action_ids` 与数据包、受控上下文及动作许可逐项比较。后续原件核验只接收 `source_packet`，不会核验交付 envelope 的这些字段。

**独立复现前提必须明确：** 先生成合法部分收盘答案，再在隔离库中主动禁用 `answer_no_rewrite` UPDATE 触发器，模拟恢复、迁移或受信写入产生自洽但语义错误的保存记录；修改交付元数据并重算 payload 摘要，同步保存事件。原始来源、数据包、数值和正文均不变。该手法沿用现有保存答案完整性测试的故障注入方式，**不证明普通用户能经 HTTP 修改数据库，也不证明生产发生过此故障**。

| 单独注入的错误 | 原始数据包/许可 | 实际回放行为 |
| --- | --- | --- |
| freshness=`live_verified`，session_state=`continuous` | unknown / unknown，源时间为空 | 接受错误展示状态 |
| completeness=`complete` | partial | 接受完整标识，与部分回答矛盾 |
| coverage 扩为 5598/5598、9/9 行业 | 单证券 1/1、行业 0/0 | 接受扩大覆盖范围 |
| action_ids=`unsupported_action` | 允许动作为空 | 接受未许可动作 ID；未证明动作被执行 |

4 个反例均证实 status、evidence 和 SSE 未拒绝，并通过隔离 ASGI HTTP 复核返回 200，SSE 含 `answer_committed`。正常生成并未复现错误状态；问题是发生上述保存数据故障后的深层语义校验遗漏。按 **P2 完整性加固项**记录，不升级为未经证明的用户越权或普通输入漏洞。

建议实现统一交付元数据约束，在提交前与 `_verified()` 共用：

1. freshness/session_state/completeness 必须等于可信 packet 的对应值；此切片应为 unknown/unknown/partial。
2. coverage 必须等于服务器重建的 context.coverage，不能仅满足 `valid <= eligible` 的结构规则。
3. action_ids 必须满足受控许可；当前切片应为空。
4. 将 task ID 对应关系、answer completeness、版本标识一并纳入明确的服务器交付约束；不依赖两个存储字段彼此自洽就视为来源正确。
5. 元数据不符时 JSON、证据和 SSE 统一拒绝并返回稳定错误码；SSE 不能先发送金融事件再发现错误。

其他已知范围限制仍保留：具体协议及原始归档/profile 未完成准入、实际认证未验证、其他任务未完整接线、120 条为 0、目标环境负载/回切/交易日观察未验收。账户及展示授权用户确认已完成，无需再问或索取 Token。

## 5. Module acceptance review

| 模块 | 本轮结论 | 后续 |
| --- | --- | --- |
| 收盘行→owner绑定快照 | 已测范围通过 | 用真实准入材料复验 |
| 未知来源时间及受限事实许可 | 正常及已有异常回归通过 | 保留收盘专用范围 |
| HTTP→outbox→worker→提交→回读 | 合成认证/来源下正常链路通过 | 不等同真实登录和生产运行 |
| 保存答案展示状态/覆盖/动作校验 | R38-01 未通过 | 修复元数据绑定，原样重跑 4 个反例 |
| 原 R34/R35/R37 保护 | 原 10 项探针通过 | 不重新列为旧缺陷未修 |
| 正式来源及其他任务 | 未验收/未交付完整接线 | 按材料映射和实际能力推进 |
| 120 条及发布 | 未通过 | 同一冻结候选执行，保持生产开关不变 |

## 6. Hardest module right now

最难的是让“正确数值、正确正文、正确状态、正确适用范围”形成同一个交付合同。现有来源行与正文绑定已较完整，但交付元数据还只做结构和局部一致性检查。应补齐此约束，再用真实来源验证业务行为，避免继续单纯增加工程测试数量。

## 7. Priority

- **P0 集成前置（已有）：** 开发闭合正式原件、版本、主数据/分类映射及用途文件材料；不能用夹具代替实料或补造历史原件。
- **P1 交付阶段（已有）：** 真实输入、认证及其他业务任务适配完成后，冻结候选实跑 120 条和目标环境验收。
- **P2 本轮新增：** 修复 R38-01，保留不可变约束，同时补深层元数据验证；这不授权修改生产约束或开关。

## 8. Recommended next step

先对 R38-01 做小范围修复，原样保留本轮 4 个红色反例，补充正常部分回答及旧 fixture 兼容回归。通过后才将新增私有收盘接线标为专项验收通过。正式来源准备可同步推进，无需重做账户确认或等待真人审核账号。

## 9. Appendix

- 基线：**152 passed，0 skipped，无警告**，另 **34 passed** 参考合同；基线去重 186 项。
- 旧原样探针：**10 passed**，单列，不重复加到基线总数。
- 新独立探针：**2 passed，4 failed**；4 个失败归并为 R38-01 一项缺口，未删断言或伪造通过。初轮与补 HTTP 复现日志均保留。
- Schema/OpenAPI：**13/13 一致**，内存重算、未覆盖导出。
- 无真实 observations 的门禁实际 **exit 1**；未生成假执行记录，当前仍 0/120。
- 前端未改、未重跑；托管 CI 未执行，不计历史前端测试为本轮结果。
- 本轮私有临时 PG 均禁用 TCP，结束停止；临时测试副本已移除。没有受检业务源码修改、服务器访问、生产迁移/部署、付费模型/供应商数据 API、预算或开关变更。

工件：`HKNA/update_report/assets/ai-engine-v2-r38-review-20261124/`。

重点文件：`independent_probes.py`、`independent-probes.log`、`metadata-replay-counterexamples.json`、`baseline-152.log`、`prior-ten-probes.log`、`reference-34.log`、`contract-check.json`、`review-verification.json`。

本机反例复现（依赖既有私有 PG 运行包，不接受生产地址；现代码预期 4 fail / 2 pass）：

```bash
python3 HKNA/update_report/assets/ai-engine-v2-r38-review-20261124/run_independent_probes.py
```
