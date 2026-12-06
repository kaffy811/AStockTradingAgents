# HKNA Engineering Suggestion Report 33

审阅主题：盘晓 A股 AI Engine V2 的 P0→P1底座；日期：2026-11-24（America/New_York）。结论：**部分通过，可继续离线开发；存在5项P1和1项P2问题，尚不满足接入现有业务或发布条件。** 本次只读审阅现有应用实现，复跑测试及增加审阅探针；没有修复应用代码、部署、连接生产或调用模型/行情源。

## 1. Review scope

范围：`backend/app/ai_engine_v2/`全部14个Python文件、2个底座/PG测试文件、SQL草案、前端V2全部10个组件、类型/API客户端/11项已有组件测试、发布检查脚本及接入README；对照PRD V2.0、update_285及现有main/router入口。

底座目前为工作区未提交新文件，不是已冻结发布候选。已将审阅时文件摘要保存到 `HKNA/update_report/assets/ai-engine-v2-code-review-20261124/reviewed-source-sha256.json`。本报告不能代替同候选完整应用验收。

## 2. Current architecture snapshot

```mermaid
flowchart LR
    A[现有认证依赖] --> B[API工厂]
    B --> C[PG幂等登记与revision CAS]
    C --> D[派发outbox]
    D -. 尚缺worker/业务适配 .-> E[主数据路由与证据装配]
    E --> F[确定性计算、模板与模型端口]
    F --> G[完整候选校验]
    G -. 尚缺完整提交runtime .-> H[答案/证据/outbox事务]
    H --> I[仅已提交SSE]
```

当前API为可注入工厂，`PostgresAdmissionStore`只覆盖登记和派发底座。正式来源仓库、预算适配、worker、答案提交/回读及旧Chat接入仍未实现；前端新组件未替换现有入口。现网问题不能据此视为关闭。

## 3. What is working well

- 模型正文先缓冲、整体校验后输出；没有生token直通金融结论的路径。
- 引用/主体/能力/模板合同校验与确定性渲染分离，异常候选整体降级；402与超时不自动重试。
- OHLCV按交易日left join，缺行/停牌保留，不逐列压缩；正值PE和大单派生口径有独立实现。
- PG使用owner+key唯一登记、请求hash和会话锁/CAS；现有4个真实隔离PG测试通过。
- 公开事件outbox与私有派发outbox分离；GET恢复不登记新任务。
- 前端缺资金不画图、少维度不伪造雷达、解析不自动执行、手动恢复筛选保留key。
- 接入文档诚实区分已实现骨架与未完成的适配、worker、120条应用验收；没有将35项局部测试包装成全链路上线通过。

## 4. Key risks

### R01 [P1] 有证券对象时，消息/风险任务被报价概况分支吞掉

位置：`backend/app/ai_engine_v2/router.py:155—160`。

复现：`平安银行的消息`返回 `STOCK_DIAGNOSIS / overview / [quotes]`；`平安银行风险预算测算`同样进入该分支。因为有target时先匹配`elif target_objects or pronoun`，计划分支永远轮不到，个股消息也没有请求事件能力。

影响：这是“执行了不回答用户问题的工具”的根因之一。后续`resolve_route`仅在`semantic_classification_required`时调用分类器，这些错误计划已经标execute，不会被L2修正。

修复：分别识别任务与对象，先形成消息/报价/计划等任务，再绑定已核实证券；有限L1不能确定时转分类/澄清，不能以默认overview成功吞掉。风险计算仍须收齐参数和规则，不代表直接执行交易。

关闭标准：明确名称和有效指代各覆盖消息、报价、风险测算；新闻任务包含事件能力；计划任务为PLAN_SIMULATION；跨公司切换正确。不仅断言active_symbol或decision。

### R02 [P1] 排名请求静默丢失自然日、方向和数量

位置：`backend/app/ai_engine_v2/router.py:108—111、172—175`。

复现：`近20自然日涨幅排名`得到 `basis=calendar_days,count=null,start=null,end=null` 却仍execute；`20天跌幅排名前3名`得到 `direction=desc,top_k=10`。

影响：前者可能执行无确定区间的查询；后者按当前区间收益指标降序返回领涨者，方向与用户要求相反。Task/Horizon契约没有阻止缺少必要槽位的execute计划。

修复：提取交易日/自然日/明确日期、排名指标方向及top_k；规定跌幅榜按收益升序或独立跌幅幅度降序，不能混用。无法支持的槽位明确澄清。Horizon跨字段校验要求count或起止齐备，并验证合法日期及顺序。复用历史窗口前也须核对TTL。

关闭标准：自然日、交易日、明确范围、涨/跌、前3/前10各组合逐槽断言；不支持输入绝不静默改成默认参数。

### R03 [P1] 证据PIT校验遗漏行情交易日和计算窗口

位置：`backend/app/ai_engine_v2/claim_guard.py:94—101`、`evidence.py:64—73`、`claims.py:TimeBasis/MetricContext`。

复现：固定截止 `2026-11-24T08:10:00Z`，仅把合成报价事实的`time.trade_date`或`methodology.window_end`改成`2027-01-05`，保留其余合法输入，模型候选仍通过且正常渲染21.40元。该21.40为既有合成夹具，不是本轮真实行情。

原因：两处只遍历六个时间戳，未检查quant_fact的交易日期、计算窗口。外层`StandardDataPacket`有future trade_date校验，但内层EvidenceContext不是同一个模型，该保护没有传递过来。

修复：共享按事实类型的PIT/窗口校验器，至少对已发生行情与收益检查交易日、window_start/end、适用复权锚点、输入快照可得时间和任务区间。验证结束不晚于截止、起止顺序与任务一致；仓库准入和最终renderer都执行。已披露未来事件应使用单独的计划事件日期语义，不能一律误拒未来业务日期。

关闭标准：未来交易日、未来/反向/不匹配窗口、无效日期、未来复权输入均拒绝或降级；历史合法数据和已公告未来事件按各自规则通过。

### R04 [P1] 数据库UUID与答案交付ID契约未统一

位置：`claims.py:234—237`、`docs/implementation/ai-engine-v2/sql/001_foundation.sql:54、67—68`；调用点`streaming.py`中的`AnswerEnvelope.model_validate`。

复现：将DDL定义的UUID run_id/answer_id原样序列化为字符串，填入`AnswerEnvelope.turn_request_id/answer_id`，两字段均被拒绝。交付协议目前使用不允许连字符的`OpaqueID`，数据库使用uuid。

影响：直接按已存记录装配SSE答案会验证失败。这并不证明不能设计ID映射，而是当前骨架没有定义或实现持久、可回读的映射；现有HTTP测试使用`synthetic_answer`替身，PG测试只到登记，因而两组各通过仍掩盖不兼容。

修复：统一公开ID为UUID格式，或明确持久的外部opaque ID与内部UUID映射、唯一约束与回放规则；不得在每次GET时重新随机生成外部ID。同步DDL、Python/JSON Schema、OpenAPI、TS及事件cursor契约。

关闭标准：真实隔离PG插入turn与answer→runtime.status→answer_committed→done→断线GET回读，使用同一套真实ID通过；增加跨run/所有者及hash拒绝测试。

### R05 [P1] 风险参数改变后，旧数量仍显示为当前结果

位置：`frontend/src/components/v2/RiskBudgetCalculator.vue:16—18`。

复现：simulate替代件返回quantity=400；修改失效价18.8→17.8后，result插槽仍收到400，没有失效或“旧参数结果”标记；这组用户参数风险预算500元，旧400股在新情景的价格损失已达880元，尚未计费用。输入允许在请求过程中继续修改，旧请求完成也可能覆盖新参数页面；失败分支只写error，未清除旧result。

修复：结果绑定不可变输入hash、snapshot_id和请求generation。输入/快照变化时立即清空或明确保留为旧版本并停止展示为当前结果；异步返回只在当前generation匹配时提交。失败不得将旧数量与“未生成数量”同时保留在当前结果区。

关闭标准：参数编辑、快照切换、编辑发生在请求中、响应乱序、二次计算失败均有组件回归；只有匹配当前参数的成功结果能作为当前数量展示。

### R06 [P2] 筛选条件编辑后旧候选未失效

位置：`frontend/src/components/v2/ScreenerWorkbench.vue:23—27`。

复现：先执行收益阈值0.1，获得OLD_MATCH；将阈值改为0.9后，确认状态和key虽已清空，但results插槽仍显示OLD_MATCH，无旧版本标记。页面会同时展示新条件与旧候选。

修复：draft变更时清除result或明确标注旧条件/旧快照；请求响应按DSL hash与generation绑定。同条件手动恢复继续使用旧key，新条件执行使用新key。

关闭标准：编辑后不把旧候选当当前结果；旧响应晚到不覆盖新条件；已有“同key恢复”用例继续通过。

以上均在未接入生产的骨架范围内复现；没有发现本轮已引入生产漏洞的证据。P1表示接入前必须解决，不表示当前线上已受到这些新文件影响。

## 5. Module acceptance review

| 模块 | 状态 | 主要问题 / 下一步 |
| --- | --- | --- |
| 六状态/公共数据包 | 局部通过 | 内外层PIT契约统一，继续补真实状态来源 |
| 因子核 | 已测范围通过 | 交易日保留、窗口、PE及大单样例通过；正式日历/复权/数据源仍未适配，不代表全因子验收 |
| L1路由 | 不通过完整接入 | R01/R02；复杂L2和全量主数据未接 |
| 证据/renderer | 部分通过 | 数值/模板约束有效，R03需修；正式归档/语义许可仓库仍待接 |
| PG登记/DDL | 局部通过 | 四项真实测试通过；完整提交/worker/ID映射与最小权限仍待完成 |
| SSE与API工厂 | 部分通过 | 完整缓冲及只读恢复方向正确；R04及真实事务回放未验收 |
| 模型/预算 | 尚未接通 | 只有Protocol与替代件测试，不能据此声称准确token预算或真实模型闭环通过 |
| 前端V2组件 | 部分通过 | 已有1037项基线通过，新增两条失败回归确认R05/R06；未接App/Chat/导航 |
| 发布检查脚本 | 缺材料时正确阻断 | 缺observations返回exit1；不等于验证了120条实际应用结果 |

## 6. Hardest module right now

最难的是“同一个真实轮次”的工作单元：主数据路由、正式快照、证据许可、预算、worker、答案提交和SSE回放现在仍是相邻骨架，尚未由真实runtime连成一个事务/状态闭环。优先做零模型、单证券、单次模板答案的完整闭环；不要同时开放模型、选股和风险页面掩盖ID与时点问题。

## 7. Priority

- P0发布工作：保持本底座不挂生产；缺120条真实应用材料时维持门禁失败。这是现有正确边界，不要求新增真人账号或扩大预算。
- P1修复：R03证据PIT、R04 ID契约、R05风险结果绑定、R01/R02路由及槽位。每项加入反例回归后再接入。
- P2修复：R06筛选旧结果；在选股器实际开放前关闭。后续再处理全量主数据性能、正式因子目录、完整规则/费用适配与真实浏览器布局。

## 8. Recommended next step

先修上述合同问题，再实现一条零模型vertical slice：真实隔离用户/会话→同key登记→正式合成快照准入→模板答案→PG答案/证据/outbox同事务→SSE和GET回放。使用两个独立worker进程与断流/崩溃/并发故障注入核验，证明不重复派发、旧答案不覆盖新上下文，然后才整合现有Chat。

## 9. Appendix

### 独立复验结果

- 原底座31项+真实隔离PG4项：**35 passed，0 skipped**；PG使用本轮唯一临时目录、Unix socket、合成用户、TCP监听关闭，结束已停止。
- 原参考合同：34项，已与31项底座一起重跑，合计65 passed；不把重复底座执行再加算一次。去重后本轮相关后端/参考测试为69项。
- 前端原全量：**1037 passed / 107 files**；生产构建通过，保留既有大chunk警告。
- 补充后端探针：7个反例观测，确认R01—R04；这是缺陷复现，不是7项应用验收通过。
- 新增前端期望正确行为的回归：**2 failed / 2**，分别复现R05/R06。临时测试文件执行后已从应用测试目录移除，原始测试与失败日志保存在证据目录，未把失败隐藏或改成“通过”。
- 发布门禁：缺实际observations时exit1，错误为材料缺失；本轮120条应用执行仍为0。
- 环境准备经历共享内存权限限制、运行包缺createdb两次失败；均发生于测试执行前，不计测试失败或通过。随后经本机隔离运行权限、使用已有asyncpg初始化完成真实测试；未安装依赖、未连接生产。
- 没有真实浏览器像素验收、全仓TS静态检查、真实供应商/模型测试、两个worker进程或两交易日验证。

### 证据目录与复跑

`HKNA/update_report/assets/ai-engine-v2-code-review-20261124/`

- `reviewed-source-sha256.json`：审阅源摘要。
- `backend-defect-reproductions.json`、`reproduce_backend.py`：后端可复现观测。
- `frontend-regression-cases.js`、`frontend-regression-failures.log`：两项红色回归及断言位置。
- `backend-and-reference.log`、`backend-isolated-postgres.log`、`frontend-full.log`、`frontend-build.log`。
- `reproduce_isolated_pg.py`：本机隔离库复验脚本，使用已有本机PG运行包，不接受生产URL。
- `release-gate-missing-evidence.json`：负向门禁结果。

后端反例复跑（仓库根目录）：

```bash
PYTHONPATH=backend backend/.venv/bin/python HKNA/update_report/assets/ai-engine-v2-code-review-20261124/reproduce_backend.py
```

原合同复跑：

```bash
PYTHONPATH=backend backend/.venv/bin/python -m pytest -q backend/tests/test_ai_engine_v2_foundation.py docs/ai-engine-v2/reference/test_contracts.py
```

前端红色回归需将审阅JS复制到`frontend/src/tests/aiEngineV2.review.temp.test.js`，只运行该文件，结束删除这个临时副本；修复完成后应把它们纳入正式测试并改为通过。不要覆盖现有测试文件或用生产环境替代隔离环境。
