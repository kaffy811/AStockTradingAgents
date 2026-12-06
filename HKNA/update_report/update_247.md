目前完成的工作汇总：

已完成

1. 集中修复并冻结一个后端候选
- 提交 `6841fe2a6f31b111e44a1a4babc9029e835c42d3`；干净源码 `/private/tmp/panxiao-report-research-source`。
- 后端镜像 `sha256:d6727fef5b8d2d6f8ac6626dff24f40658267d43c2c66893982a1d34e5cf82d6`；处理器 `eda82a8860421450c6779be600854e890cd6820341964f525e45f0ba0d65c5b1`；发布清单 `c8591fab35b248925b522cde7677b5c7249301326f78727ab5665eb7a88af0cb`。
- 研发费用原表定位、累计流量和时点比较边界、合计收入与组成项目解释、聚合证据粒度及章节/综合共同契约已进入同一候选。没有以复用旧报告、放宽主题分母或改写旧结果替代生成。
- 干净检出隔离 PostgreSQL 回归 **281 项通过**，日志 `/private/tmp/panxiao-consolidated-final-tests.log`。本轮未修改前端，沿用固定前端 `d857882f7640b6289be475b56a3dfbb963678ac9` / 镜像 `sha256:9200220d7ab8c3cf9728a4b3812781ccec2e34dcac799b9de3a136dcb0fa5c15`，不重复计入旧前端测试。

2. 已执行目标部署与回切往返
- 候选 → 已验证旧镜像 `874f02714f7c` → 当前候选的实际代理往返全部完成。各阶段公共严格就绪、数据库版本 `g1b2c3d4e5f6`、受保护入口无登录拒绝均核对。
- 当前目标后端发布标识 `full-report-6841fe2a6f31`，公开 Beta 保持关闭。旧镜像及服务器内备份保留，无本次迁移、破坏性清理或数据库降级。
- 证据 `assets/full-report-tonight-release/consolidated-deployment-proof.json`。

3. 同一原件准备新的不可变证据构建
- 样本 `000333.SZ-2025-q3`，报告 ID `22842`，原件 SHA `9367216dcb6d6aaf15d3cfe5b7dc375b665eb3c8946d82d0725fefde48913a90`。
- 新构建 `57b6ce222f315112c19919706c6522f4203370640ce45fc5ee519fa5ce159ed9`，11 页、24 个来源段、52 条事实，其中 4 条研发费用事实是两个原表经济单元格的两种证据投影，不能当作四个独立经济数据。
- 来源缺口和冲突均为零，旧构建清单哈希未变。字段和来源齐全不等于专业 G1-V 或全文分析完成。

4. 当前唯一真实模型验收运行已启动
- run `569a22c4-76a3-4a8c-badf-3387c04e27df`；请求键 `52dd9f8a-e0b2-4fcd-ac2b-f13c490705f5`。
- 绑定上述镜像、处理器、清单及新构建；完整输入 SHA `f85cfc8ccd272f4cb37f054fc9d989f94d350b59e16da051bc166302f0ae4f93`，服务器重新计算一致。公开财报投影有自己的哈希，不等于完整输入哈希。
- 使用真实 Gemini `gemini-3.8-flash` 冷调用。阶段总上限保持 10,000,000 tokens，历史 6,314,936，加本次启动前生产计费或保留 2,662,227，启动前余额 1,022,837。完整计划预估上界含单次预留余量 1,000,000，不是消费保证；每次实际调用仍必须通过 PostgreSQL 账号/全局原子预留。
- 未更换模型/密钥或增加额度；新增 402 立即停调，未知用量保留。父报告未 ready 时不运行付费七问；独立财务错误未关闭时不发布。
- 本轮已于 2026-11-13 13:26 UTC 前后终止为 **partial**：34 次实际成功调用，实际计费 549,072 tokens，缓存与未知用量均为零。16 项 supported、5 项 scope_limited、4 项 evidence_gap；四组综合两组通过。完整结果 SHA `1339f7c3c3a6ceee73723b4a14162c17c1a4da079c3a223a2815c53058de3901`。未执行付费七问、未发布。阶段累计 9,526,235，剩余 **473,765**。
- 当前已校验章节投影 `assets/full-report-tonight-release/consolidated-public-review-progress.json`。最终投影另存 `consolidated-public-review-final.json`。最终投影也不等于质量签核；两类独立 AI 继续复评。

5. 当前候选的无模型运行控制
- 配额失败 run `949b9139-e8f7-4286-9092-77d502790f29`：`ANALYSIS_QUOTA_EXCEEDED`，模型与登记调用均为零；仅该测试进程 run 限额为 1，正常账号/全局额度未动。
- 两个独立进程同键返回当前同一 run，尝试/代数均为 1，无额外 worker 或模型调用。
- 取消后的迟到 checkpoint 被 `ANALYSIS_WORKER_FENCED` 拒绝；输入修改被 PostgreSQL `P0001 / FULL_ANALYSIS_INPUT_IMMUTABLE` 拒绝并回滚；旧候选按当前版本拒绝发布且旧哈希保持一致。
- 已有不同真实账号在目标服务读取私有轮次被拒绝，原账号可恢复相同输入；这是服务层隔离证据，不冒充真实 Google 登录或普通用户浏览器阅读。
- 对应证据分别为 `consolidated-quota-control.json`、`consolidated-idempotency-1.json`、`consolidated-idempotency-2.json`、`consolidated-target-controls.json`、`consolidated-isolation.json`。

---
下一步：你需要操作

第一步：无需重复登录、审核接入或部署操作。当前父报告 partial，保持停调及 Beta 关闭；不得重复执行 `/private/tmp/panxiao-consolidated-run.py` 分配新键重跑。完整终态、额度和投影已更新 `assets/full-report-tonight-release/current-status.json`。

第二步：父报告 ready 后，以原固定七问和当前候选执行一次追问验收，并完成独立技术/财务 AI 复评及目标只读负载。已有账号/登录流程由验收端使用，不伪造认证、不新增权限或代签。父报告 partial/failed 或出现 402 时，停止付费后续并记录实际原因。

第三步：仅当同一候选的内容、七问、两类独立 AI 和目标环境门槛通过，才登记发布并开启 Beta，再核对普通用户正式页面、归档 PDF 点击与刷新。任何失败立即保持或恢复关闭。专业双人签核/G1-V 尚未完成，不将 AI-only Beta 标为专业审核通过。

补充只读验收：当前目标服务并发 8 次恢复同一完整私有结果，失败零次、P95（最近秩）1,126.60 ms、首次读取 600.65 ms；这是已有服务身份的实际数据库/服务读取，不冒充普通账号 HTTP/Google 浏览器。证据 `consolidated-read-load.json`。归档 PDF 的公共 HTTPS 哈希与原件完全一致，错证券和错哈希均 404；结果修改被 `23000 / FULL_ANALYSIS_ARTIFACT_APPEND_ONLY` 拒绝并回滚，旧结果哈希保持不变。

四项主题及综合只读谓词定位见 `consolidated-gap-diagnosis.json`。存在机器误拒与真实语义错误两类问题；不得将修复谓词等同财务通过。现有 473,765 余额不足以稳妥容纳已有完整冷生成（本次 549,072）加七问及单次预留余量；当前 partial 不属于可重试失败，也没有跨候选选择性续跑功能。不能通过复制旧调用、修改账本、改终态或跳过真实调用门槛伪装同一候选完成。

停止后实测账本：2026-11-13 13:31:00 UTC，生产计费或保留 3,211,299，阶段累计 9,526,235/10,000,000，活动任务零、Beta 关闭。即使剔除本次已有 10 次章节修复调用，其余 24 次实际仍为 405,481；加七问预估低端 100,000 已为 505,481，超过 473,765 余额，尚未计入单次预留余量。该比较是可行性估算，不把预留总和当消费，也不保证下次真实用量一致。具体离线纠正与预算判定见 `consolidated-budget-feasibility.json`。
