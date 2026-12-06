# G1 v1.2：追加式审核与账号权限

本轮交付 N05 的后端审核基础链。N01/N02 的 44 个字段缺口、累计恢复的 54 项专业复核，以及 N06 的页面、模板和财务标注，仍需真实人员和后续工程闭环。没有批准真实账号、执行专业签核或启用 G2。

## 本轮验收范围与结果

- 后端定向 **249 项通过**：保留原 203 项，新增 46 项；新增中 41 项使用真实私有 PostgreSQL，5 项为 schema/日志单元测试。
- 覆盖角色授予/撤销、伪造身份字段、管理员无隐式审核权、自审拒绝、重复请求、双会话竞争、输入/规则变化、证据损坏、实际提交时失败、撤回与分页回放，以及 UPDATE/DELETE/TRUNCATE 和防护缺失检查。
- 新增端到端样本为真实 25 页财报的准备、提交、独立账号复核及回读。账号是临时测试账号，API 认证身份使用替代依赖；未执行真实 Google 登录或真实人员财务审核。
- 正式在线空库升级、空审核库降升、增量离线 SQL 通过；有审核/授权数据时，downgrade 被明确拒绝以保留审计。
- 整条历史链从空库生成离线 SQL 时，既有 bootstrap 的 `sa.inspect` 不支持离线连接；保留错误记录，未修改旧迁移。本轮离线验收范围为 `z4a5b6c7d8e9 ↔ a5b6c7d8e9f0`。
- 没有重跑 40 份整批语料准备；量化解析源码逐文件核对与 update_230 一致，原期间、金额及标签回归保留。字段/页面数量沿用该已验基线：44 项未决、54 项待专业复核、157 页版面及 15 页 OCR。
- 没有真实账号授权、人工财务通过、模型调用、前端页面改动或生产部署。G1-V 未通过，全文完成仍为 0。并发验证为单测试进程中的独立数据库会话，不声称完成多进程/目标部署负载验收。

[验收汇总](../HKNA/update_report/assets/full-report-g1-review-workflow/summary.json) · [测试日志](../HKNA/update_report/assets/full-report-g1-review-workflow/backend-regression.log) · [用例定位](../HKNA/update_report/assets/full-report-g1-review-workflow/verification-cases.json)

## 审核流程

```mermaid
flowchart LR
    A[管理员明确授予角色] --> B[operator 读取绑定原件的审核材料]
    B --> C[提交标注或映射建议]
    C --> D[不同账号的 reviewer 独立复核]
    D --> E[追加批准或驳回记录]
    E --> F[可撤回、可回放，旧记录保留]
    F --> G[映射规则实现及新 build 复验]
    G --> H[G1-V 其他条件继续核验]
```

- `operator` 提交提案；`reviewer` 批准/驳回。即使同一账号同时具有两个角色，也不能复核自己的提案。管理员身份用于授予/撤销角色，本身不赋予读写审核资料的权限。
- 每次检查数据库中的账号启用状态和当前角色；不信任请求自填的 actor、role、approval 或认证缓存中的管理员标记。角色授予/撤销同样追加记录。
- 管理角色时按 UUID 顺序锁定相关账号。写审核时按账号 → build → 报告顺序使用 `FOR NO KEY UPDATE`；一次操作仅使用一个数据库会话。
- 每个要求项保存线性记录链。客户端提供当前记录 ID 及请求键；并发竞争得到一次提交和一次明确的版本冲突；同键同请求回读原记录，同键不同请求拒绝。
- 所有写入提交后才返回成功。锁等待、SQL 及整次请求分别有界；异常回滚，不自动重发。

## 输入与证据约束

服务器材料包含证券、准确报告、报告期、原件 hash、清单/证据指纹、原单元格及按 hash 打开的归档链接。字段、页和模板分别为独立审核目标。

提案绑定 `build_id + revision_id + PDF hash + manifest hash + evidence hash`。审批只引用不可变提案，不能同时替换提案的事实、原件或结论。服务器核验：

1. 当前报告的证券、期间、标题、披露日期、原文地址及文件 hash 与修订一致。
2. 归档路径、修订契约、解析/提取/诊断/模板规则与当前候选相符。
3. 原件字节、引用页面文件、单元格 ID 和目标范围有效。
4. 标为既有事实核验时，重新检查实际本期合并事实，而不只接受“covered”字样。
5. 未披露判定需检查全部实质页；关键内容仍有版面/OCR 缺口或已存在核验事实时拒绝相反判定。

输入变化时拒绝旧签核；历史记录保留，但有效批准状态转为 pending。撤回仅使旧决定失效，可在原件丢失或输入变化时使用历史 binding 与当前记录 ID 执行，仍须具备当前有效权限。签核后的页面损坏也会使回放失效，不继续显示为有效批准。

原文、标注和映射建议都是数据，不执行脚本、不调用模型、不访问标注中的网络地址。错误日志不复制数据库参数或审核正文。审核身份只从登录账号取得。

## 审核结果与 G1 分开

支持的提案：`verified`、`mapping_candidate`、`needs_review`、`source_not_disclosed`、`manual_page_reviewed`、`requires_ocr`、`template_candidate_reviewed`。按目标限制使用范围。

- `verified` 是已有机器事实的人工复核记录；没有本期核验事实的缺项不能以此补齐。
- `mapping_candidate` 保存原件依据、解释和规则版本建议。批准不执行规则、不生成金额；仍须实现受控规则、创建新 build 并复验。
- 手工看过页面不等于完成 OCR，不能把不可变原页改成 native_text。
- 模板审阅绑定当前 build 的模板内容和报告类型。draft 不因此直接成为生产模板；批准配置及新版本激活仍待实施验收。
- 当前接口始终明确返回 `g1_accepted=false`、`fact_publication_allowed=false`。它没有替代完整 G1-V 判断，也不更改全文分析状态。
- 未提供“无依据批量改未披露/不适用”或从待审 JSON 导入批准状态的入口。

## 数据库与迁移

新增 migration：`2026_11_11_0002_evidence_review.py`，版本 `a5b6c7d8e9f0`，父版本 `z4a5b6c7d8e9`。

- `evidence_review_role_events`：授权人、角色、被授权人、授予/撤销、序号、上一事件、请求键与时间。
- `evidence_review_records`：绑定快照、目标、提案/批准/驳回/撤回、操作者及角色、序号、引用记录、请求/内容指纹和时间。
- 两表拒绝 UPDATE、DELETE、TRUNCATE；服务会检查四个保护触发器实际存在且启用。仅 create_all 建表不满足运行条件。
- 非空审核库拒绝删除这两张表的 downgrade，防止误删签核历史。生产回切保留新增表和数据，采用向前修复；不要为回切旧应用而删除审核历史。

仅在选定环境配置好专用 `DATABASE_URL` 后执行正式 migration。不可把以下操作指向线上试跑：

```bash
cd /Users/kaffy/Documents/TradingAgents/backend
DATABASE_URL="${FULL_REPORT_TEST_DATABASE_URL:?请先设置隔离数据库}" \
  .venv/bin/python -m alembic upgrade head
```

## API 与操作顺序

前缀：`/api/v1/internal/full-report-reviews`。所有请求使用现有登录凭证；没有新增模型 API Key。真实 Google 登录、本机新界面及生产部署不在本轮验收内。

| 方法 / 路径 | 用途 |
| --- | --- |
| GET `/me` | 读取当前账号角色及是否可管理授权 |
| POST `/users/{user_id}/roles/{operator或reviewer}` | 管理员追加授予或撤销 |
| GET `/users/{user_id}/roles` | 管理员读取授权历史与当前角色 |
| GET `/builds/{build_id}/targets/{field或page或template}/{target_id}` | 读取绑定材料，`?page=17` 可取原页；最多 8 页 |
| POST `/builds/{build_id}/targets/{kind}/{target_id}/records` | 提交提案、批准/驳回或撤回 |
| GET `/builds/{build_id}/targets/{kind}/{target_id}/records` | 回放，支持 `after`、`limit`；包含当前有效状态与失效原因 |

`field` 的 target_id 使用六类要求 ID：`operating_income / net_profit / parent_net_profit / operating_cashflow / total_assets / parent_equity`；`page` 为物理页；`template` 使用 `template`。

以下 UUID 为示例，新操作应生成新 UUID；同一次操作重试保持原值。管理员先读取角色历史，再提交角色变更；首次 `expected_previous_id` 为 null，后续使用上一角色事件 ID。系统不会默认给管理员或普通账号开放审核。

```json
{
  "request_key": "7e4268c5-502a-4a93-b816-02d89355c75a",
  "expected_previous_id": null,
  "granted": true,
  "reason": "明确指定该账号承担本次财务标注或独立复核职责"
}
```

待审 JSON 中的旧 build ID 不能当作目标环境已存在的数据。先在目标隔离库登记原件并运行现有准备命令，使用该环境实际返回的 build ID。不要从待审 JSON 导入批准状态。

```bash
cd /Users/kaffy/Documents/TradingAgents
PYTHONPATH=backend \
DATABASE_URL="${FULL_REPORT_TEST_DATABASE_URL:?请先设置隔离数据库}" \
REPORT_PDF_DIR="${FULL_REPORT_TEST_PDF_DIR:?请先设置原件持久化目录}" \
backend/.venv/bin/python backend/scripts/prepare_full_report_evidence.py \
  --report-id "${REVIEW_REPORT_ID:?该环境已登记的报告 ID}" \
  --ts-code "${REVIEW_TS_CODE:?完整证券代码}" \
  --template "${REVIEW_TEMPLATE:?bank 或 non_financial}"
```

操作者先 GET 目标材料，核对 `report_identity` 和 hash 归档原件，再 POST 提案。直接复用该 GET 的 `binding` 与 `head_id`；`verified` 引用目标中的 `fact:<fact_id>`；规则建议使用 `mapping_candidate`，提供 `page:<页>` / `cell:<页>:<cell_id>`、annotation 和 rule_version。模板使用服务端返回的 `template_ref`。

另一 reviewer GET 同一目标后，提交 `action=approve/reject`，`expected_previous_id` 与 `reference_id` 都指向提案 ID，保留同一 binding。决定请求不能再提交 disposition、证据或 annotation 替换原提案。

遇到响应丢失，用原请求键和原请求内容恢复，不能为重试分配新键。写响应同时提供 current_head_id、record_is_current 和 current_review_state；旧批准被撤回后重放，不能仅按旧记录的 action 显示为当前批准。角色变更响应的 current_granted 同样表示真实现状，旧授权重放不会恢复已撤销的权限。遇到 409 先回读当前状态，不自动覆盖别人的复核。撤回同样引用当前记录并说明理由；operator 仅可撤回自己的待审提案，reviewer 可撤回当前决定。

## 后续工作

1. 指定真实的标注人和独立复核人；本轮没有给真实账号授权，测试账号和测试签核均已随临时库删除。
2. 原 20 项与新 34 项按最新服务端 build 读取材料，分别签核；旧待审文件只作索引，不作为批准来源。
3. 对剩余主体 22、币种 22 项形成有原文依据的专业裁决，再实施受控规则与新 build 回归。
4. 继续 157 页版面、15 页 OCR、40 份财务标注、正式模板、历史修订和章节等 G1-V 条件。单份实际通过后才能进入该份 G2。

## 定向复验命令

沿用现有私有 Unix socket 测试库约束，不使用线上或普通业务数据库；以下命令不会自动配置真实账号或授予真实人员角色。

```bash
cd /Users/kaffy/Documents/TradingAgents
PYTHONPATH=backend \
FULL_REPORT_GOLDEN_DIR="${FULL_REPORT_TEST_PDF_DIR:?固定官方语料目录}" \
TRADING_CHAT_TEST_PG_URL="${FULL_REPORT_TEST_DATABASE_URL:?私有测试库}" \
REPORT_PDF_DIR="${FULL_REPORT_TEST_ARTIFACT_DIR:?专用测试产物目录}" \
COMPANY_V2_REPORT_PDF_DIR="${FULL_REPORT_TEST_ARTIFACT_DIR:?专用测试产物目录}/company-v2" \
ENABLE_CREATE_ALL=false SECRET_KEY=isolated-review-test-only \
GEMINI_API_KEY= OPENAI_API_KEY= DEEPSEEK_API_KEY= TUSHARE_TOKEN= REDIS_URL=redis://127.0.0.1:1 \
DATABASE_URL="${FULL_REPORT_TEST_DATABASE_URL:?私有测试库}" \
backend/.venv/bin/python -m pytest -q \
  backend/tests/test_full_report_reviews.py \
  backend/tests/test_full_report_foundation.py \
  backend/tests/test_full_report_g1_gaps.py \
  backend/tests/test_full_report_remediation.py \
  backend/tests/test_full_report_layout_cells.py \
  backend/tests/test_report_chat_readiness.py \
  backend/tests/test_chat_principles.py \
  backend/tests/test_chat_review_r9.py \
  backend/tests/test_chat_review_r10.py
```
