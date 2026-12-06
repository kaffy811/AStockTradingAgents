# 盘晓 Engineering Suggestion Report 41 — R1/10独立复验

## 1. Review scope

对照R1任务书、update_309及冻结包，检查`beta_scope.py`、`beta_equity_source.py`、规划/映射脚本、R40整问覆盖、Gemini隔离预算/适配/回放及其数据库链路。未重新评估生产或财报全文功能。

**结论：R1有条件通过，允许进入R2开发；新增1项P2须在R2真实取数前关闭。不是生产发布通过，也不是全部新增探针通过。** 第1轮已消耗，剩余9轮；整改并入R2，不重置轮次。

## 2. Current architecture snapshot

当前实际链路：固定五只身份/能力合同 → 纯有限请求规划 → 私有签名原件准入 → `BetaAdmittedClose`。末端尚不是可发布事实；专用捕获、共享账本有限slot约束及Beta快照桥接留R2。

独立应用验证仍运行私有ASGI、临时真实PostgreSQL、合成认证/来源及持久提交/SSE/证据回读。Gemini测试用替代传输；旧两笔真实模型记录仅只读检查。没有将新合同接入生产入口，未替换原行业准入。

## 3. What is working well

- 543个受检源码文件及18个配置/材料摘要一致；原16探针与R40四反例逐字节一致。
- 独立复跑：后端255、工具/参考合同43、原探针16、原R40四反例4，全部通过，无跳过。R40-01在“整问不被片段冒充完成”的有限范围独立关闭；不表示已实现多概念完整作答。
- 额外来源边界探针6项：正常准入、重复日线、错manifest、过期profile、未来身份五项符合预期；畸形JSON一项失败，见下文。
- 原120独立应用重跑为22通过/91失败/7阻塞，与开发冻结记录逐项状态一致。独立核验Beta50映射为26项隔离应用通过、24阻塞；真实来源加模型交付仍0，不改原120预期或失败数。
- 两笔历史模型回执的输入/响应摘要与原键回读一致，实际usage合计2,421 tokens；来源仍为合成夹具。未启动付费库、重建批准、消费剩余额度或新增countTokens。

## 4. Key risks

### R41-01 / P2：畸形原件未转换为稳定的准入拒绝

位置：`backend/app/ai_engine_v2/beta_equity_source.py:183–187`，以及`admit`的异常转换末端。

独立探针在合成私有归档中保留正确签名回执，只把其raw响应改为合法JSON数组`[]`。`decode_json`成功，但`payload.get`抛出`AttributeError`，未转换为`BETA_SOURCE_NOT_ADMITTED`。正常/四个拒绝对照通过。复现见`source_boundary_probes.py`及`source-boundary-probes.json`。

影响是来源处理异常分类不稳定，R2捕获/准入接线若直接依赖稳定错误合同，会出现未分类任务失败。**未观察到错误数据获准、越权或金融事件泄漏；此反例是有签名权限的合成归档故障注入，不是普通用户可伪造回执的证明。** 因此不阻止R2开发，须在真实捕获前修复。

修复要求：访问字段前显式验证顶层对象、data对象、fields字符串列表和items列表的形状；畸形原件统一转领域拒绝，保留内部原因码。不要用吞掉全部Exception的方式掩盖系统故障。补顶层数组/null/字符串、错误data类型、正常原件回归；本轮复现原件和探针不覆盖。

其他已知边界：profile中的归档引用、请求manifest摘要不能单独证明实际请求经过共享额度预留；R2须由固定服务端capture映射、已审核任务slot和原子账本约束建立联系。本轮没有把规划器`executable=false`当作运行时发送保护。

## 5. Module acceptance review

| 模块 | 职责 | 本轮判定 | 后续动作 |
|---|---|---|---|
| BetaScope/身份材料 | 固定五只、能力与关闭范围 | 合同及最小证据摘要核对通过；真实行情0只准入 | R2对照真实stock_basic；本轮未重新浏览官方PDF |
| 请求规划 | 2次元数据+5次首日日线；第二日最多6次 | 纯规划通过，非执行许可 | R2绑定最终窗口、真实日历、参数及固定request_id |
| BetaEquityAdmission | 原件/身份/交易日/用途/数值校验 | 有条件通过，R41-01待修 | 修正形状检查后接真实归档 |
| R40整问覆盖 | 禁止局部答案假装整问完成 | 有限范围独立关闭 | 保留四句及待处理范围回归 |
| Gemini隔离适配 | 预留、派发、usage、停调、原键回读 | 当前隔离执行域技术复验通过 | 真实来源负载仍待R3；非生产全账号额度证明 |
| Beta50 | 可执行入口及证据映射 | 26隔离通过/24阻塞 | 真实认证、关闭能力、源/模型和回滚仍逐项验收 |

### 跨owner HTTP合同裁决

Beta已认证用户读取其他owner或不存在run的状态、证据、SSE接口统一返回**404 + CHAT_TURN_NOT_AVAILABLE**，不泄漏对象存在性、答案、证据或金融事件；未认证为401。同幂等键不同请求仍409。可见对象上的其他授权问题另按对应合同处理。

独立I10观察到三个读端点均404且无泄漏，符合上述Beta子合同；**原120的I10仍按旧403预期保留失败，禁止静默改题转绿。** Beta-DELIVERY-3包含真实认证/目标环境要求，仍阻塞，待R6完整验收。

## 6. Hardest module right now

关键路径已经从“全市场/九行业材料”缩到单证券真实取数的三个执行点：同一共享账本有限slot约束、一次发送的专用捕获、原件准入到不可变快照。三者需一起形成真实证据；继续增加离线清单或测试数量不能替代这一交付。

## 7. Priority

- **P0（原定R2任务）**：在原权威provider_requests预留事务落实账号/manifest/slot/参数/窗口约束，无清单旧路径拒绝且旧计数保留；实际捕获端关闭自动重试/跳转/环境代理；建立服务端capture_id到原件、准入及快照的绑定。
- **P2（R41-01，但真实取数前完成）**：修正原件JSON形状及领域拒绝，原样复跑独立反例。
- 不扩展行业、选股、财报、全文或页面大改；供应商与模型预算保持分离。

## 8. Recommended next step

按`docs/implementation/ai-engine-v2/rounds/r2-review-addendum.md`执行R2。先完成上述三点及R41-01，在最终可审核执行包齐备后处理必要的有限批准，再按真实时钟/日历执行首日7次。第二日期未知，最多6次；不自动顺延、补采或沿用旧7天草案。R2不调用Gemini/countTokens。

R2交付必须含真实raw/回执、五只逐值准入、共享计数/无清单拒绝、快照和证据回读；若未真实执行，写清具体原因，不将合成材料计作正式准入。生产、财报和全文仍保持原状态。

## 9. Appendix

证据目录：`HKNA/update_report/assets/ai-beta-r1-independent-review-20261129/`。

- `run_independent_checks.py`及四份日志/XML：本机独立临时PG重跑；`isolation-receipt.json`记录仅删除本轮临时容器及测试副本。
- `source_boundary_probes.py`、`source-boundary-probes.json`：额外6项，5符合预期/1失败。
- `app120/`：本轮独立原120实际执行；`independent-application-validation.json`复核50映射、I10及历史模型记录。
- `freeze-verification.json`、`artifact-validation.json`：源码、配置、身份摘录和旧回执摘要核对。

独立应用候选摘要因本轮重新生成的合成bundle/grant引用而不同；source_manifest完全相同。它不是同一生产镜像/正式来源候选通过的证明。初次额外探针使用临时目录别名被归档防符号链接保护拒绝，改为真实路径后复跑；该脚本路径问题不计业务缺陷。
