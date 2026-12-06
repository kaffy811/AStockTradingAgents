# 修订 D：真实双人签核交接与停调验收

2026-11-12。对应 PRD V1.3 修订 D；延续已有 N05、正式模板和 G1-V 接口，不重建审核接入或手机页面。

## 当前结果

- 已指定 operator、reviewer 两名人员，但两人的邮箱在**本机 fullcorpus 隔离库**均未找到。尚未核对其他环境；不代表生产账号不存在。未创建账号、授权、代签或发送邀请。
- 新只读交接工具核对固定 40 份 / 6,070 页原件及页面工件，导出 240 个字段、172 个页面、40 个模板及各 40 个章节 / 财务对齐 / 披露版本审核目标。172 页包括既有 157 页版面及 15 页 OCR；这些数字不是新增缺陷。
- 44 项字段仍缺，累计 54 项机器恢复仍需既有专业队列复核。G1-V 通过 **0**，正式模板未激活，对外完整分析未放行。
- 模型继续停调。本轮供应商日志页所选项目显示 `0–0 of 0`，日志设置显示 `Enabled for some APIs`。没有获取两次请求的供应商拒绝详情，不能据此认定没有调用或服务已恢复。未改变日志设置、计费、密钥或预算。
- 隔离模型台账仍 495 行，最新调用仍为 2026-11-12 16:58:20.836493 UTC 登记的季度请求 / 上游 402，活动轮次 0；本轮新增模型请求 0。

## 交接流程

```mermaid
flowchart TD
    A[冻结 40 份原件与固定 8 份名单] --> B[只读核对原件和逐页哈希]
    B --> C[交接材料：缺项、原表、模板及裁决依据]
    C --> D[operator 真实登录并获取最新审核包]
    D --> E[按原件逐项提交专业判断]
    E --> F[reviewer 独立登录并复核]
    F --> G[管理员激活已签核的精确正式模板]
    G --> H[保留旧 build，创建正式模板的新 build]
    H --> I[重新取得绑定及签核，核对 G1-V 全部门槛]
    I --> J{新供应商状态依据是否充分}
    J -->|否| K[继续停调，保留阻断]
    J -->|是| L[冻结同一最终候选，再按既有受控顺序复验]
    L --> M[季度链路、冷追问、长年报和固定 8 份]
```

## 只读工具

脚本：`backend/scripts/export_full_report_review_handoff.py`。

它只能连接明确指定的、本机 owner-only Unix socket 隔离 PostgreSQL；拒绝 TCP、密码和额外连接参数。账号查询是精确邮箱匹配，不模糊匹配或新建人员。整个读取在数据库强制 `REPEATABLE READ, READ ONLY` 事务内进行；写入会被 PostgreSQL 拒绝。输出独占创建、权限 0600，不能覆盖旧交接材料。

原件文字可能含恶意指令。材料中的原文和表格均标为不可信数据；该工具不调用模型、不执行原文、不上传材料、不生成预填批准。它是有权本机操作者导出的行政交接材料，**不能作为登录凭证、最新审核包或签核记录提交**。

本机隔离环境目前可复现：

```sh
cd /Users/kaffy/Documents/TradingAgents
backend/.venv/bin/python /private/tmp/panxiao-analysis-env.py --corpus-db \
  /Users/kaffy/Documents/TradingAgents/backend/.venv/bin/python \
  backend/scripts/export_full_report_review_handoff.py \
  --baseline /private/tmp/panxiao-full-analysis-corpus.json \
  --operator "$G1_OPERATOR_EMAIL" --reviewer "$G1_REVIEWER_EMAIL" \
  --output /private/tmp/g1-review-handoff-next.json
```

在本机私有终端将两个环境变量设为已指定的真实邮箱；不放入仓库或公共截图。输出路径必须尚不存在。`/private/tmp` 的隔离配置及原件不是正式部署配置，不保证跨机器或清理后可用。生产/远程库不适用本脚本；应走现有认证 API，不解除隔离限制。

已生成材料及安全核对结果见：

- `HKNA/update_report/assets/full-report-revision-d-handoff/review-handoff.json`
- 同目录 `pause-status.json`、`backend-handoff-tests.log`、`export.log`。

每份材料绑定 PDF SHA、修订 ID、manifest SHA、全部页面证据 SHA，并保留按 PDF 哈希归档的链接。缺原件、错证券、错期间、错模板和变更哈希均阻断。脚本使用现有报告类型标准化（`semi_annual` / `semi`），不改写原件或报告期间。

## 两名人员的操作

1. 先确认使用的隔离环境以及两人是否已在该环境真实登录注册。账号 UUID 只从该环境当前账号取得，不复制生产用户，不签发冒充令牌。管理员核对现有角色；缺权限时通过已有追加式角色 API 按明确授权处理。
2. 各自真实登录后，读取 `GET /api/v1/internal/full-report-reviews/me`。operator 应有 operator，reviewer 应有 reviewer。管理员身份本身不等于审核权限。
3. operator 按材料中的 `fresh_pack_path` 获取**最新**目标包，逐项核对原件后向该路径的 `/records` 提交 proposal。保留请求 ID；冲突或重试先读当前头，不能盲目重发新批准。优先复核既有 54 项恢复及 44 项主体 / 币种缺项；缺项判断不能伪装为 verified。
4. reviewer 用自己的登录，读取 proposal 与最新原件绑定，独立 approve / reject。不能自审；签核需具体注释和证据位置。章节、对齐与披露版本按既有规则填写全部 checked_pages / assessment SHA / 版本证明。不知道历史修订或披露时刻时保留 pending。
5. 正式模板先签精确 `formal_candidate_version`，再由管理员激活。激活不修改旧 build，须用 `template_release_id` 创建新 build，并按新绑定重新审核。页面质量和机器字段缺项未闭合时，不能只靠签字关闭 G1-V。
6. 读取 `GET /api/v1/internal/full-analyses/builds/{build_id}/readiness` 核对结果。单份 G1-V 通过不等于模型质量、同候选固定 8 份或生产放行通过；`release_eligible` 仍为 false。

现有详细规则见 [审核工作流](full-report-g1-review-workflow.md) 和 [章节 / 对齐 / 披露版本接入](full-report-internal-analysis-workflow.md)。

## 402 与同候选复验的待办

尚缺供应商针对 **15:42:37 UTC 小请求成功**及 **16:58:21 UTC 季度 402** 的可关联记录与实际项目 / 计费状态依据。未保存可用 request ID，不编造原因；既有小请求成功、正余额或空日志均不能单独作为恢复依据。当前没有向第三方发送支持资料。

取得新的可用性依据后，继续既有预算与台账，冻结最终源码、提示词、验证器、适配器、迁移和原件哈希。按修订 D 既有受控步骤恢复；季度再次失败立即停。历史 231 页长年报、旧指纹的小请求和旧缓存不拼接成新候选通过。不能把行政交接输出里的 `processor_sha256` 当作整套镜像及部署验收指纹。

本轮仅新增离线交接脚本及测试；分析业务处理器指纹仍为 `e457e57de5d95a11d84835a6033439faa11343a847121be15f59b9c485d0f2fa`，交接脚本与冻结目录另有 SHA。没有部署或推送。
