# V1.5 全 AI Beta：实现、交接与分步启用

本实现承接 [全 AI Beta 政策](panxiao-v1.5-ai-only-beta-release-policy.md)。真人账号、角色和专业签名不再作为这一路研究辅助 Beta 的必要条件；原专业 G1 和正式模板流程继续保留真实语义。本轮仅离线开发，没有模型调用或部署。

## 发布与内部任务分开

```mermaid
flowchart TD
    A[内部任务：开发权限及本人归属] --> B[固定报告、原件、完整输入与结果]
    B --> C[服务端重新核对原件、行列、期间、公式和页面覆盖]
    C --> D[重新计算内容及跨章覆盖]
    D --> E[独立技术 AI 和财务 AI 复验记录]
    E --> F[同一镜像及清单的真实生成、固定追问和运行验收]
    F --> G[追加自动验收记录：专业状态不变]
    G --> H{全部通过且显式发布?}
    H -->|是| I[受认证保护的 Beta 报告快照]
    H -->|否| J[内部局部结果或不可用]
    I --> K[每次读取复核绑定、发布状态及总开关]
    K -->|失效或撤回| J
```

普通 Beta 用户访问 `/research/full-report-beta`。后端仅提供认证的 `GET /api/v1/full-analysis-beta` 和 `GET /api/v1/full-analysis-beta/{publication_id}`，再次检查账号是否有效。没有生成、重试、追问、导入或发布的普通用户 POST。该路径不触发模型，不读取其他人的内部任务；只返回显式发布资源的白名单内容，不返回内部 owner/run、用户问题、事件、模型调用或预算台账。原件链接仍按答案 PDF SHA 指向公开披露文件的归档版本。

原 `/api/v1/internal/full-analyses` 继续要求开发权限和本人归属，不因政策改变开放。内部轮次始终 `audience=internal`、旧 `release_eligible=false`，数据库约束不变。`GET /api/v1/internal/full-analyses/{run_id}/automated-readiness` 只读重算自动状态，不启动生成。内部轮询中的未验收状态不是发布批准。

## 版本化自动状态

`beta_contracts.py`、`beta_assurance.py`、`beta_store.py` 实现：

| 字段 | 含义 |
| --- | --- |
| assurance_mode | 固定 `automated_only`，不模拟人工角色 |
| evaluation_policy_version | 当前 `ai_only_beta_v1` |
| human_review_status | 固定 `not_performed`，不写入专业批准 |
| automated_data_status | 原件与输入重放、字段/指标/期间、页面质量/分类、模板及公式来源检查 |
| automated_content_status | 当前内容契约、各主题、跨章综合及结果缺口重新核对 |
| independent_ai_status | 技术及财务两份当前输出复验，各原问题及固定参考主题检查；不同上下文，不以同一身份换名充数 |
| runtime_verification_status | 同候选真实生成、七个固定追问及失败任务，与目标环境运行记录同时核对 |
| analysis_completion_status | 未开始、处理中、局部、失败/取消、未验收或自动完成；没有把局部结果叫完整 |
| beta_release_eligible | 服务端判定，数据/内容/独立 AI/运行均通过才可为 true；不等同已经显式发布 |

数据、内容或运行失败不能被两个 AI 的一致意见抵消。首次开放只接受固定八份的原件、证券和报告类型，不因难例失败换样本；保留 56 个固定追问、184 个参考主题 ID 和每份四维评分，每维至少 4/5。参考答案正文不进入注册表或生成输入。当前主题契约还要独立满足，不能仅靠旧参考主题数量通过。

银行自动适用性规则、44 项映射、页面/OCR 和分类仍属技术/数据缺口。没有通过的银行主题不自动豁免；不再要求等待真人签核，但也不把技术缺口改成人工已批准。后续自动适用性改造需新规则、原件依据和复验，不伪造旧正式模板激活。

## 持久记录、权限与证据来源

迁移 `g1b2c3d4e5f6`（父 `f0a1b2c3d4e5`）新增 `full_analysis_beta_assessments` 和 `full_analysis_beta_release_events`。两表追加式、拒绝 UPDATE/DELETE/TRUNCATE；有记录时拒绝 downgrade，回退应用必须保留数据。检查触发器缺失时停止操作。显式发布/撤回有幂等键、当前事件 ID 和串行锁；重复请求不重复发布，旧版本不能覆盖新撤回。昂贵重验后再查发布头，避免读取期间的撤回被忽略。

注册记录绑定 run/input/result、PDF/版本/build、模板要求哈希/版本、策略和候选（处理器、镜像摘要、发布清单 SHA）。代码、原件、模板或候选变化后重新判定，不继承旧通过。源文件存在、页 JSON 和哈希、重提事实/公式均在读取发布结果时重验；没有用永久缓存绕过原件丢失。

复验证据只能由拥有内部轮次的既有管理员通过本机管理入口导入，没有赋予 AI 虚构人员权限，也没有开放普通账号写入通过标记。导入文件经严格 schema、长度、枚举、重复 ID 和观察文本 UTF-8 SHA256 校验；不执行文档或原件内指令。运行成功还必须在数据库找到该候选生成的真实官方 Gemini 调用、非缓存且用量已知的成功记录，覆盖全文/章节/综合，以及固定追问快照；同候选另有失败任务及不可变失败事件。

两份 AI 复验和目标环境日志仍属于**受控发布方提交的可审计证言**。文本哈希只能证明所导入字节一致，不能证明评审者或日志绝无虚报。系统检查其绑定与数据库交叉证据，不把 `execution=actual_ai_review` 本身当独立真实性认证。独立流程须保存实际上下文/模型与原始观察；没有执行就保持未验收。不能将本轮测试合成件导入为真实验收资料。全 AI 一致不保证财务绝对正确。

## 发布准备与恢复清单

默认配置：

```dotenv
FULL_ANALYSIS_BETA_ENABLED=false
FULL_ANALYSIS_BETA_IMAGE_DIGEST=
FULL_ANALYSIS_BETA_MANIFEST_SHA256=
```

总开关只控制已发布快照阅读，不启动模型或 worker。新轮次只有在服务端配置了有效的固定镜像摘要和清单哈希时才登记 `execution_candidate`；旧轮次不能靠后填配置变成同候选真实验证。

1. 冻结代码、构建固定镜像并形成唯一发布清单，记录上述两项摘要；迁移、就绪、认证和旧功能冒烟按现有门禁完成。可以先交付修复代码，Beta 关闭，worker/新分析保持停止。本轮尚未产生固定镜像和目标清单，也没有执行迁移到既有环境。
2. 供应商恢复以受控财报负载的实际成功、成本及失败路径为目标；不把供应商书面 402 根因当永久前置。本轮不恢复调用、不换 key、不扩额或自动重试。后续在已有预算和明确范围内安排真实生成及固定追问。
3. 两份独立 AI 读取同一当前输出及冻结原件，按 I01–I08、F01–F10、184 主题、32 评分和 56 追问分别留证。先交付离线可验项，不将“交接”写成独立复验通过。固定八份整体尚未通过的状态继续保留；当前政策不开放八份之外的报告。
4. 目标环境验收真实登录、跨用户/报告隔离、幂等、取消及迟到任务、审计约束、旧结果、归档 PDF、失败停止/配额、负载与回退。除成功的数据库交叉记录外，仍需保存实际浏览器/代理观察，不用本机替代环境代替。
5. 导入实际复验记录，服务端只登记自动判定；通过后再显式发布指定 assessment。总开关启用是另一动作。未通过的结果不公开，普通用户看到空范围或不可用。
6. 出现关键错误先关闭总开关或追加指定发布资源的 withdraw；保留原件、轮次、评估和事件。回切旧镜像前验证其兼容新增数据库版本、公共入口及已有证据回读；不能为回切破坏性降级或清空审计数据。实际旧镜像、代理切回和目标负载仍需验收。

管理入口（只列操作方式，本轮没有导入或发布）：

```sh
cd /Users/kaffy/Documents/TradingAgents/backend
.venv/bin/python -m scripts.manage_full_analysis_beta --help

# 使用已有受控管理员 ID、实际 RegisterAssessment 文件及目标环境配置。
# assess 只评估记录，不启用开关或自动发布。
.venv/bin/python -m scripts.manage_full_analysis_beta --actor <admin-uuid> assess --input <private-verification.json>

# 首次发布省略 --previous；后续必须传当前事件 ID。每次请求使用新幂等键。
.venv/bin/python -m scripts.manage_full_analysis_beta --actor <admin-uuid> publish \
  --assessment <assessment-uuid> --request-key <request-uuid> --reason '同候选已通过的限定报告发布'
.venv/bin/python -m scripts.manage_full_analysis_beta --actor <admin-uuid> withdraw \
  --assessment <assessment-uuid> --previous <current-event-uuid> \
  --request-key <new-request-uuid> --reason '关键问题停止该报告开放，保留审计数据'
```

`RegisterAssessment.verification` 包括候选、技术/财务 reviews、目标环境 runtime_checks、固定七个 followup_run_ids 和 failure_run_id。字段以 `beta_contracts.py` 为准。每条检查含 check_id/status/observation/artifact_sha256；不得包含密钥、令牌或登录材料。生产配置和摘要不应通过 URL、普通账号或前端传入。

## 本轮实际范围

交付为开发、自测及离线交接准备。Beta 新页面可运行，服务默认关闭，实际可开放报告为 **0**；当前新模型结果和独立复验结果均未补造。此前 R2 包仍是历史冻结基线，不能用新策略将其旧版本回答变成当前候选结果。当前截图、真实 Google 登录、真实调用、固定负载、目标代理及固定镜像尚未在本轮验收。独立 AI 交接包应与这些未执行状态一同交付。
