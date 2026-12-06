# 盘晓 Engineering Suggestion Report 42 — R2/10独立复验

## 1. Review scope

对照update_312、R2技术说明和原任务，检查原件解析、有限任务/共享账本、一次捕获、不可变capture/snapshot、应用入口、SQL004/005和操作脚本，并核验交付tar包的独立执行能力。

**结论：R2工程部分通过，真实来源目标仍未完成；新增R42-01/P1阻断当前固定包的服务器执行。当前不是“只需手动上传”。先修包，再请求用户上传新包。** R41-01在本轮独立关闭。累计开发交付2轮，剩8轮；本次独立复验不另计开发轮次。

## 2. Current architecture snapshot

固定五只/最终任务manifest → 原provider_requests账本及SQL触发器有限slot保护 → 私有持久intent+一次HTTP捕获 → 签名原件 → 独立验收库capture → 不可变snapshot → 私有ASGI状态/证据/SSE。

本机完整仓库可用上述链路处理合成原件。服务器固定包为44个执行文件，另含manifest及身份等材料；尚未证明可脱离完整仓库执行。生产主app、模型调用、财报与全文均未接通或开启。

## 3. What is working well

- 556个冻结文件摘要匹配；tar包SHA-256与交付回执一致，44个执行文件逐一与包内字节核对一致，无绝对路径、路径穿越、链接类归档项。
- 独立临时PostgreSQL回归：后端292项、工具/参考合同43项、原保护探针16项、R40四反例4项全部通过，无失败/跳过。
- R41原6项探针与上一轮逐字节一致并独立复跑6/6通过，包括此前畸形JSON数组反例，关闭R41-01。
- 有限账本使用原provider_requests，不另建额度桶；触发器限制账号、固定slot、顺序、参数、policy、窗口和原共享计数。门禁到期不自动放行旧路径，需保持其影响范围可见。
- 包的失败发生在第一笔预留事务中，没有发送真实HTTP；未知结果不重发、原件与回放保护的现有完整仓库回归保持通过。

## 4. Key risks

### R42-01 / P1：固定包遗漏真实预留路径的延迟依赖

**位置：`backend/app/services/provider_request_budget.py:157`。**

`PostgresAccountPermit.reserve`在确认有效policy后执行：

```python
from app.services.chat_industry_ranking import MARKET_ZONE
```

44文件执行清单没有该模块。现有打包冒烟只验证导入/帮助，未进入这一延迟导入路径，因此不能证明包可执行有限采集。

独立复现：原样解包已交付tar到临时目录，子进程使用Python `-I`且只添加包内backend路径，连接本轮新建的合成PostgreSQL权威库，对已登记任务第一slot实际调用`reserve`。结果退出1，报`ModuleNotFoundError: No module named 'app.services.chat_industry_ranking'`。同一任务/数据库用完整仓库执行模拟捕获成功；已发送模拟响应1次，真实供应商/模型0次。独立测试是**1项失败**，不能被292项完整仓库回归覆盖。

影响：独立部署该包无法完成首次预留，更无法执行7次真实取数。若改为叠加到已有完整仓库，可能悄然使用未纳入44文件摘要的宿主代码，仍不能作为该固定包的受检执行闭包。

修复要求：优先把共享预算所需的上海时区常量移至无业务依赖的公共模块，或在预算模块直接使用标准库ZoneInfo；保持既有日/分钟预算语义。不要为取一个时区常量把整套行业、模型、数据库业务依赖搬进首发采集链。

必须重新打包、生成新的执行/包摘要；不得修改旧包与历史回执。包内运行时依赖须纳入冻结，目标Linux环境验证不能只执行`--help`。

## 5. Module acceptance review

| 模块 | 职责 | 独立结论 | 后续动作 |
|---|---|---|---|
| parse_original/准入 | 原件结构、字段与数值验证 | R41修复通过 | 保留旧6探针，不覆盖历史失败 |
| 有限共享账本/SQL004 | 账号、slot、窗口和旧计数 | 完整仓库隔离回归通过 | 目标环境安装与真实调用方约束尚未验收 |
| BetaOnceCapture/journal | 一次发送、未知停调和原键回读 | 合成传输/本机进程测试通过 | Linux进程死亡、真实原件待验 |
| capture/snapshot/SQL005 | 原件绑定、不可变持久化、回读 | 两库合成应用回归通过 | 五只真实来源准入0 |
| 固定执行包/operator | 独立服务器执行 | **R42-01失败** | 修闭包，重新冻结并原样复验 |
| 原120/Beta50 | 应用/发布质量 | 开发保留22/91/7及26/24 | 本轮未重跑整套120；不得把旧结果升级为真实验收 |

上传扩展拒绝记录来自开发交付的`upload-blocker.json`，本轮未再次操控浏览器、修改权限或用新访问通道绕过其限制。当前先修包，上传问题留待合格的新包形成后处理。

## 6. Hardest module right now

难点是“受检完整仓库”到“实际服务器固定执行闭包”的一致性。包内顶层导入成功不能覆盖延迟导入、运行时文件或宿主模块回退；否则本机全绿、服务器首笔失败会持续重复。

## 7. Priority

- **P1，先于上传/批准/真实捕获**：修R42-01，重新冻结包，使用原独立包执行探针验证第一slot预留，随后在脱离仓库的环境完成7个模拟slot、五只capture/snapshot和重复执行不新增发送。继续测试旧账本计数、取消/死亡、窗口过期与提交不明。
- **既定R2业务目标**：合格包在目标环境按摘要核验后，完成私有profile/归档、用途材料、同一权威库有限批准及首日7次真实取数；第二日期另行确认，最多6次。
- **R3付费门槛保持**：真实来源、最终候选和有效模型预算未过，不调用Gemini/countTokens。不借旧付费账本、旧7天草案或十轮目标绕过批准。

## 8. Recommended next step

下一个开发交付首先修复包依赖并关闭R42-01，不再把用户手动上传旧包列为当前第一阻塞。修复交付沿用累计轮次，不另起R2或重置十轮计数；R2真实来源目标在取得实际证据前保持未完成。

新包应交：新旧摘要、完整运行闭包、禁止仓库回退的独立捕获/回读日志、目标Linux验证、原保护不退化及下一次有限请求审核对象。随后才处理合格新包的上传和真实取数。

## 9. Appendix

本轮资产：`HKNA/update_report/assets/ai-beta-r2-independent-review-20261129/`。

- `run_independent_checks.py`及四组日志/XML：292/43/16/4均通过。
- 原`source_boundary_probes.py`、`source-boundary-probes.json`：6/6符合预期。
- `package_runtime_probe.py`、`run_package_probe.py`、`package-runtime.log/.xml`、`package-runtime-observation.json`：独立包实际预留失败与完整仓库对照。
- `freeze-verification.json`、`package-byte-verification.json`、`test-counts.json`：冻结/打包字节及测试统计。
- 复验结束仅更新轮次计划JSON中的独立复验结果，其余555个受检文件不变；前后摘要差异见`post-review-freeze-verification.json`，业务代码与固定包均未修改。
- 两份isolation回执：仅本轮临时容器和测试副本被清理；未操作原付费库或其他容器。

首次包探针运行因审核脚本未注册database夹具而在setup中止，已保留为`probe-harness-initial-*`；补齐夹具后重跑，最终报告中的运行时缺依赖失败才是产品发现，不将夹具错误计入业务缺陷。
