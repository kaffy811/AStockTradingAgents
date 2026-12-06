---
目前完成的工作汇总：

已完成

1. N05 后端审核基础链
- 新增 `full_report_review.py`、`review_contracts.py`、`reviews.py` 和内部 `full_report_reviews.py` 路由；已接入 app。
- 字段、页面和模板分别读取绑定证券/报告/原件的材料；操作者提案、不同 reviewer 复核，改判或撤回新增记录，不修改旧签核。
- 管理员显式授予/撤销 operator、reviewer；管理员没有隐式审核权限。每次检查数据库的账号状态和角色，不接受请求自填审核人、角色或批准状态。
- 同键同请求恢复原记录，同键不同请求拒绝；CAS 防并发覆盖。重放同时返回当前撤回/撤权状态，不能把旧批准或旧授权当成现状。

2. 证据与发布约束
- 核对原件、清单、页面与单元格指纹，以及修订/规则版本；输入变化、原件或页面损坏时拒绝签核，回放不显示有效批准。
- 输入失效或原件丢失后，仍可由有权限的人员按历史 binding 撤回当前决定；不会借此批准失效资料。
- 映射建议、页面审阅或 draft 模板获复核不执行规则、不生成金额、不提升原页质量。接口明确返回 G1 未接受、事实不可据此发布。
- 已有事实复核重新检查本期合并事实；不能把存在的已核验值改为未披露，也不能在未检查全部内容时批准未披露。
- 本轮真实财务审核仍为 0。量化解析和原 203 项回归保留，44 项字段缺口、54 项待专业复核均未自动关闭。

3. 正式数据库迁移与保护
- 新增 migration `a5b6c7d8e9f0`，父版本 `z4a5b6c7d8e9`，建立追加式角色事件和审核记录表。
- 两表禁止 UPDATE、DELETE、TRUNCATE。保护缺失或禁用时，接口拒绝操作；开发环境 create_all 不能替代正式 migration。
- 非空审核库拒绝删除审核表的 downgrade；回切应用需保留新增表和审计数据，采用向前修复。
- 角色管理按账号 UUID 排序加锁；审核按账号→build→报告使用 FOR NO KEY UPDATE；一个事务只用一个会话，避免再次产生外键锁升级死锁或嵌套取连接。

4. 本机隔离复验
- 后端定向 249 项通过：原 203 项及新增 46 项；新增中 41 项连接真实私有 PostgreSQL，5 项为纯单元测试。不是全量后端或生产验收。
- 验证越权、伪造身份、自审、重复/并发、角色撤销竞争、输入变化、证据损坏、真正的提交时故障、撤回、回放与数据库保护。并发为同测试进程中的独立数据库会话，未宣称两个独立 OS worker 验收。
- 新增真实 25 页财报的准备及审核回读用例。API 身份依赖使用替代件，未做真实 Google 登录、真实人员签核或浏览器审核页验收。
- 在线从空库升级、空审核库降升和本次增量离线 SQL 均通过。有审计数据时拒绝降级的用例通过。
- 完整历史链从空库的离线导出在既有 bootstrap 的 sa.inspect 处失败；错误日志已保留。本轮未改旧迁移，离线通过范围仅为新增迁移 z4↔a5。
- 没有重跑 40 份整批准备；与 update_230 的量化解析/固定语料相关源码逐文件指纹一致。新增真实账号授权 0、人工通过 0、模型调用 0、生产部署 0；G1-V 未通过，全文完成 0。

5. 使用说明与验收产物
- [审核流程、API、数据库与复验命令](../../docs/full-report-g1-review-workflow.md)。
- [汇总](assets/full-report-g1-review-workflow/summary.json)、[测试日志](assets/full-report-g1-review-workflow/backend-regression.log)、[用例定位](assets/full-report-g1-review-workflow/verification-cases.json)。
- [在线迁移](assets/full-report-g1-review-workflow/migration-online-upgrade.log)、[在线往返](assets/full-report-g1-review-workflow/migration-online-roundtrip.log)、[增量升级 SQL](assets/full-report-g1-review-workflow/migration-incremental-upgrade.sql)、[增量降级 SQL](assets/full-report-g1-review-workflow/migration-incremental-downgrade.sql)。
- [旧 bootstrap 离线限制记录](assets/full-report-g1-review-workflow/legacy-full-offline-error.log)、[量化基线源码未变](assets/full-report-g1-review-workflow/quantitative-baseline-unchanged.json)、[本轮源码指纹](assets/full-report-g1-review-workflow/source-fingerprints.json)。

---
下一步：你需要操作

第一步：在隔离候选执行正式迁移，准备原件/build。旧待审 JSON 仅为索引，使用目标环境实际返回的 build ID；不得直接从文件导入“批准”。数据库配置及准备命令见使用说明，勿对线上试跑。

第二步：由现有管理员为真实标注人与独立复核人分别授权，使用 `/api/v1/internal/full-report-reviews/users/{user_id}/roles/{operator或reviewer}`。没有真实管理员/角色授权时，普通账号会被拒绝；本轮未自动赋予任何真实账号权限。

第三步：对原 20 项、新 34 项分别核对原值/单位/期间/主体；对剩余主体 22、币种 22 形成原件依据和正式裁决。批准映射建议后，仍须实现受控规则并生成新 build 复验，不是直接给现有缺项填数。

第四步：继续处理 157 页版面、15 页 OCR，完成 40 份财务标注、正式模板、历史修订和章节等 G1-V 门槛。本轮审核 API 不是 G1-V 自动放行服务；单份真实通过后，才能进入该份 G2。
