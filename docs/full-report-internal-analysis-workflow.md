# 盘晓｜全文财报内部分析运行与验收

2026-11-12。开发基线为 [PRD V1.3 修订 C](panxiao-g1-remediation-g2-g3-tech-prd.md) 与[开发交接](panxiao-v1.3-development-handoff.md)。本说明对应内部开发功能；不是生产部署许可或 G1-V 通过证明。历史实测基线见 [update_232](../HKNA/update_report/update_232.md)；最新后续验证见 [update_233](../HKNA/update_report/update_233.md) 及其附件。

## 运行链路

```mermaid
flowchart TD
    A[官方 PDF 归档与哈希] --> B[逐页清单和字段机器核验]
    B --> C[冻结原件、证据、模板和规则版本]
    C --> D[持久任务登记：账号与请求 ID 唯一]
    D --> E[同版本 worker 领取、租约和代际校验]
    E --> F[账号、全局、单轮额度同事务预留]
    F --> G[Gemini 逐工作包解释]
    G --> H[原文定位、数值与声明校验]
    H --> I[独立模型阶段检查支持度]
    I --> J[九个章节与四组跨章节综合]
    J --> K[不可变结果快照]
    K --> L[内部网页、原件、追问、打印]
    B --> M[G1-V 审核缺口]
    M --> L
    H --> N[无依据内容仅保留拒绝原因]
```

“独立模型阶段”指另一次支持度检查，不是独立专业人员签核。所有结果由服务端固定 `audience=internal`、`release_eligible=false`、`full_analysis_complete=false`。普通账号即使修改页面或请求参数，也不能创建或读取内部草稿。引用只指向已登记报告的指定 PDF 哈希归档；PDF、新闻文字、模型输出与用户问题均作为不可信数据，不授予工具执行权限。

## 隔离环境准备

1. 使用单独 PostgreSQL、PDF 持久目录和现有登录环境；不要使用生产库进行实验。备份数据库和 PDF 归档，核对现有迁移版本。
2. 在后端运行环境配置 `LLM_PROVIDER=gemini`、`GEMINI_MODEL` 和 `GEMINI_API_KEY`。密钥放在后端运行时密钥配置或未纳入 Git 的 `backend/.env`，不得放入前端 `VITE_*` 变量、截图、下载文件或日志。
3. 设置 `REPORT_PDF_DIR` 到持久卷。API 与 worker 必须读取相同原件/页面归档、数据库和同一版本源码。只准备原件/指标索引不会自动生成全文分析。
4. 使用已获准的内部开发管理员账号。此功能不自动授予任何账号管理员、operator 或 reviewer 权限；真实人员授权与专业审核沿用[既有 N05 流程](full-report-g1-review-workflow.md)。本轮浏览器使用合成隔离账号，不能替代真实 Google 登录验收。

在已核实的隔离环境、项目根目录执行：

```sh
cd /Users/kaffy/Documents/TradingAgents/backend
.venv/bin/python -m alembic upgrade head
.venv/bin/python -m alembic current
```

本批迁移从 `a5b6c7d8e9f0` 到 `e9f0a1b2c3d4`。新增分析运行、产物、事件、模型调用、额度、正式模板激活和额度结算记录。已有审计数据时降级会拒绝删除；不要清表来绕过保护。历史 bootstrap 的整链离线导出限制未在本批修复，增量离线 SQL 与新空库在线往返分别验收。

正常启动现有 API；在另一进程启动持久任务 worker：

```sh
cd /Users/kaffy/Documents/TradingAgents
PYTHONPATH=backend backend/.venv/bin/python backend/scripts/run_full_report_worker.py
```

API 与所有 worker 升级后都须重启。任务记录处理器哈希，worker 只领取与自身版本一致的任务；旧快照保留回查，不能换规则后直接续写。长时间运行的 worker 发现磁盘源码变化会停止当前操作并要求重启。正式使用应由进程管理器监管，而非依赖浏览器或临时终端持续在线。

## 配额与重试

| 配置/限制 | 默认值 | 本机真实验收 |
| --- | ---: | ---: |
| `FULL_ANALYSIS_ACCOUNT_DAILY_TOKENS` | 4,000,000 | 用户明确授权 8,000,000 |
| `FULL_ANALYSIS_GLOBAL_DAILY_TOKENS` | 12,000,000 | 保持默认 |
| `FULL_ANALYSIS_RUN_TOKENS` | 2,000,000 | 保持默认 |
| `FULL_ANALYSIS_ACCOUNT_DAILY_CALLS` | 250 | 固定验收配置 550 |
| 全局每日调用 / 每轮调用 | 600 / 150 | 保持默认 |
| 每账号同时活动任务 | 2 | 保持默认 |
| 单次结构化输出上限 | 8,192 tokens | 同上 |

上述额度是全文分析独立预算，不代表旧聊天预算已被替换。调用前按保守文本字节量、输出和协议开销预留；已确认用量在同事务中更新账号/全局/单轮计数，并追加不可变结算记录。未知、超时或客户端未取得完整响应的调用继续占用保守预留，不能凭估计退款。确切请求的同账号原始模型响应可复用，但当前声明校验仍必须重跑，旧最终答案或审核通过状态不能灌入。

“恢复本轮结果”只读取现有运行，不创建新任务。“重新生成一轮”明确创建新 ID。服务端只允许恢复已登记的额度失败或明确的 429 拒绝，次数受限；SDK 自动重试关闭。未知供应商结果、截断、解析失败不隐式重发。预算触顶立即停止，页面与持久状态一致。单次输出加长仍须先预留，不提高账号硬上限。

## 网页与接口

现有内部入口：公司页内部工具 → 全文深度分析；也可直接打开 `/research/full-report`。选择已准备原件后手动启动。刷新或关闭页面不取消后台任务；重新打开带 `run` 的地址恢复相同快照。取消提交实际持久状态，并通过 generation 拒绝迟到 worker 写入。切换报告或重新生成会清空旧追问和请求键。

| 接口 | 用途 |
| --- | --- |
| `GET /api/v1/internal/full-analyses/catalog` | 可选原件与 build |
| `POST /api/v1/internal/full-analyses` | `{build_id, request_key}` 登记分析 |
| `GET /api/v1/internal/full-analyses/{run_id}` | 状态、真实进度、模型使用与不可变结果 |
| `POST .../{run_id}/cancel` / `retry` | 取消 / 恢复已登记的可重试失败 |
| `POST .../{run_id}/followups` | `{question, request_key}`，基于父结果快照的新持久任务 |
| `GET .../builds/{build_id}/readiness` | 有效审核、页面、模板和原件缺口 |
| `POST .../template-releases` | 独立签核精确配置后，由管理员激活正式模板记录 |

所有读写检查数据库中的当前内部权限；结果还按账号归属隔离。接口不缓存私有答案。追问只用父快照、重新核对原件绑定，证券/报告/期间冲突在调用模型前拒绝。快照未覆盖所问指标时返回数据不足，不推断“原件未披露”；不自动拉其他报告、行情或新闻。

正式模板激活需要 `source_build_id`、当前独立 `approved_review_id`、`request_key`、服务器规则导出的精确 `formal_version`。通用草稿批准不足以激活。激活后须通过准备流程的 `template_release_id` 创建新 build；撤回原批准会使关联激活失效。该链已实现，但真实财务/模板签核、章节对齐及历史披露版本裁决未完成，当前 readiness 不会放行对外完整分析。

## 验收操作

1. 从冻结的 [8 份名单](../backend/tests/fixtures/full_analysis_pilot_v1.json) 选原件，记录 PDF/build/处理器/模型/规则哈希与运行 ID，不因失败替换样本。
2. 检查逐页清单覆盖全部实质文本；OCR/版面页原状态保留。不能用 top-k 或少量首页代替全文。模型无依据声明应被拒绝，缺章/缺综合必须是局部结果。
3. 逐条打开原表：地址包含 PDF 哈希和物理页。对照原表列、主体、期间、币种、单位；数字仅来自已准入事实或 `Decimal` 公式，展示事实/公司解释/系统判断/待证假说的区别。
4. 刷新恢复相同 run/result 哈希，确认模型调用数不增加；追问生成单独子任务并保留父快照绑定。测试跨股票/跨报告问题在模型前被拒绝。
5. 测试移动阅读、证据展开及打印预览；打印时保留草稿声明、限制和原件依据，不执行实体打印。
6. 复跑全部 40 份固定语料，保留 54 项机器恢复待专业复核、44 项主体/币种未决、157 页版面、15 页 OCR、5 份零字段。原件准备成功或字段齐全不等于 G1-V。

真实模型、数据库故障测试、替代登录 Chrome 和真实身份/专业审核要分开统计。当前没有生产发布、真实账号授权或对外完整结果。

## 2026-11-12 后续实施：审核闭环与诊断

最新记录见 [update_233](../HKNA/update_report/update_233.md)。PRD 保持 V1.3 修订 C，不能通过改版本号代替 V1.5 验收。

- 新迁移头为 `f0a1b2c3d4e5`，扩展原 N05 的审核目标约束，不删除旧记录/签名；存在新增裁决记录时拒绝降级。
- 新增三个 `kind`：`section`、`alignment`、`publication`，目标均为 `all`。现有 `/api/v1/internal/full-report-reviews/builds/{build_id}/targets/{kind}/all` 读取审核包，末尾 `/records` 追加记录，继续沿用 operator/reviewer、禁止自审、CAS 和撤回规则。
- 提案必须回传包内的 `assessment_sha256`、`rule_version=g1-adjudication-v1`、对应 `required_disposition`、`required_checked_pages`，填写专业核对说明，并引用首个要求页。章节/对齐必须核对所有非空白页；章节尚未归类、对应段落/页范围不符、关键字段不齐或存在冲突时不能关闭，先修复并重建证据。
- 披露版本还须提交 `publication_attestation`：`official_disclosure_id` 与原文文件标识一致，`original_url` 与该版官方 URL 一致，`confirmed_available_at` 必须有时区并与快照保守可得时刻一致，`version_class` 为 `original_as_disclosed` 或 `corrected_as_disclosed`。这份内容必须由真实人员核对官方登记/历史资料后签署，不是代码自动证明历史版本；不知道时保持 pending。
- 独立批准生效时 readiness 可关闭对应门槛，撤回/输入变化后重新阻断。G1-V 仍需其余字段、页面、正式模板全部合格；内部分析的 `release_eligible=false` 和对外 complete 门槛没有改变。
- 旧请求的序列化保持原幂等哈希；新增可选字段为空时不注入旧记录，不改写历史审计。

一次性小探针脚本为 `backend/scripts/probe_full_analysis_model.py`，只允许私有隔离库和合成账号。它也先注册/预留、再通过系统 Gemini 严格 Schema 通道调用。请求键固定、提示携带本轮 nonce 避免旧成功缓存掩盖当前状态；普通 worker 不领取诊断任务，重试入口和财报执行器也拒绝将它当完整分析。

**本批真实探测已经执行，随后季度请求再次 402，当前不要再运行探针或 worker。** 后续经明确授权核对供应商状态后，才使用固定请求键做新的单次诊断；同键只回读已有结果，不允许自动重试或随机换键冲撞供应商限制。小探针成功仅证明该次通道有效，不等于财报链路/首批 8 份通过。

页面现在区分本地额度、供应商 402/429/503，不将 402 文案写为“余额耗尽”。诊断保留客户端接收时刻 UTC、实际 host、有限安全码、可安全提取的请求 ID（若有）及密钥哈希指纹；不保存完整 key、原始 prompt、账单详情或原始错误正文。

手机复验使用 Chrome 的原生设备工具栏。上轮浏览器能力请求后 DOM 保持 1100 的情况不能当网页响应式缺陷或手机通过；本轮已实际核对 `innerWidth=clientWidth=scrollWidth=390`、`innerHeight=844`，检查历史报告阅读、引用展开、追问输入及打印入口，结束后恢复桌面。它是桌面 Chrome 模拟，不替代真实手机、真实身份和部署代理验收。
