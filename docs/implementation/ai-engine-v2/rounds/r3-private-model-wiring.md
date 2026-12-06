# R3 第6次交付：私有模型接线与单笔执行约束

日期：2026-11-29（America/New_York）。对应 suggest46。状态：**本机工程交付、待独立复验；真实模型验收未完成**。

## 交付范围

保留 R2 的五份真实私有收盘原件及已关闭任务。新增入口只组合既有来源、用途门禁、受限模型预算和同一轮次服务，不挂载到 `app.main`，不触发新增 Tushare 请求，不启用网站、财报或全文分析。

```mermaid
flowchart TD
    A[R2 已验收的私有 capture / snapshot] --> B[重新核验归档、证券、owner、快照摘要]
    B --> C[冻结单笔请求、幂等键、提示与模板]
    C --> D{外部模型用途是否匹配且有效}
    D -->|未知、过期、范围不符| X[网络前拒绝]
    D -->|通过| E[目标数据库与实际登录角色核验]
    E --> F[同事务锁定请求并预留账号、任务、全局额度]
    F --> G[countTokens 前再次核验用途及预算]
    G --> H[generateContent 前再次核验]
    H --> I[保留原始回执及实际 usage]
    I --> J[占位符及事实守卫；服务端渲染价格]
    J --> K[事务提交答案、证据及事件]
    K --> L[GET / evidence / SSE；历史回放不调用模型]
    G -->|失败、超时、取消或未知| M[保留占用、停调、不重试]
    H -->|失败、超时、取消或未知| M
```

## 核心实现与边界

| 文件 | 本次实现 |
| --- | --- |
| `backend/app/ai_engine_v2/model_use.py` | 外部处理单独授权合同；绑定 owner、来源包、快照、接收方、项目、凭据摘要、精确 wire 摘要及期限；核对同范围用户同意和依据归档。 |
| `private_model_application.py` | 显式模型组合；只接受冻结的请求及幂等键；预留前与两个网络入口分别复核用途。 |
| `target_trial.py` | 新的单笔目标预算适配器；认证角色必须为实际受限登录，不能是管理员 `SET ROLE`；核对数据库集群/库 OID 见证；绑定唯一任务域。 |
| `target_permissions.py` | 生成明确的列权限与 RLS 清单，限定 owner、会话、快照、capture、policy；只生成，不自动安装。 |
| `sql/006_target_model_trial.sql` | 目标执行域及不可回退计数约束；须由独立安装账号显式执行，不能作为启动迁移。 |
| `trial_budget.py` | 抽出共有账本状态机；目标绑定在预留事务内核验。原 `TrialBudget` 的本机地址限制保持。 |
| `gemini_trial.py` | 固定端点、禁止重试/重定向；非成功 HTTP 的结构化响应也保留供核账，不输出密钥及正文。 |
| `trial_runtime.py`、`beta_source_application.py` | 通过注入复用原提交、证据、历史校验和 SSE 出口；旧默认入口仍为纯模板。 |
| `router.py` | 将明确的“收盘价”识别为报价任务，避免进入概况后被单笔模型合同拒绝。 |
| `scripts/run_ai_beta_model_case.py` | `check / execute / replay`；只检查不安装、续期或预留额度；结果文件独占创建，权限 0600。 |

外发请求使用 `restricted_close_selection.v1` 思路：证券代码、交易日、非个人的上下文/事实 ID、指标和单位、声明合同、固定模板及缺项代码。**不外发真实价格、原始报告/新闻正文、自由用户问题、owner、账户归属或来源配置。** 固定系统提示和输出限制同时纳入 wire 摘要。

这是一笔“受控模板选择 + 服务端数值渲染”的最小模型链路，**不能称为深度分析质量通过**。历史行情仍保持 `unknown / partial`，不能因为模型成功而标为实时、完整或任务全部完成。

用途记录的 HMAC 只能证明归档一致。必须实际核对适用条款、最小字段及项目付费标准层；不能以营销说明、密钥存在、布尔开关或本机合成材料代替真实依据。**不强制索取本任务不需要的网站商用授权**；私有外部处理与网站展示分别判断。代码拒绝未知用途，不代表已经认定供应商禁止这种最小字段处理。

## 新预算与旧预算分开

本批只交付**未批准**的单笔提案：0 次新增 Tushare，1 次 countTokens，最多 1 次 generateContent，累计预留 20,000 tokens、人民币 200 分。不是 20 次提案的批准，也不转用旧账面剩余 3 次 / 60,000 tokens / 600 分。

正式 policy 必须同时绑定新批准、具体数据库、受限角色、owner、capture/snapshot、原始用途记录、请求、幂等键、模型/项目/凭据摘要、提示、模板、执行包、镜像与时间窗。`install_target_policy` 不由请求入口调用；角色不能新增 policy、删除执行域或降低计数。单例域拒绝第二份 policy 重置额度。未知请求占用不释放，失败不通过换 ID 续发。

账号/任务/全局三桶均属于这份唯一单笔隔离 policy，不是跨生产、旧本机试验及任意第三方程序的通用账户总账。执行前需沿用“旧任务停止、其他模型通道关闭”的调用方边界；不据此宣称生产共享预算已验收。

代码暂沿用 `gemini-3.8-flash`、标准层输入 0.75 / 输出（含思考）3.75 USD/百万 tokens、汇率保护上界 10 CNY/USD，价格有效日期至 2026-12-31。它是有限执行的保守核账配置，不是实际账单或现汇。执行前仍须确认项目和适用价格。[Google 定价](https://ai.google.dev/gemini-api/docs/pricing)、[API 条款](https://ai.google.dev/gemini-api/terms)。Contributor 层不被本合同视为标准付费处理依据。

## 固定候选与实际验证

- 执行包：`HKNA/update_report/assets/ai-beta-r3-wiring-20261129/r3-executor-v1.tar.gz`。
- 包 SHA-256：`d76902b5688bb3156d774ecf442ac8c478af9a4c168797238a5290773ece3b43`。
- 52 份执行文件摘要：`b4859940949e940e7d20d3f016f01852a0429434ac33d31eca625d69043a1ac7`。
- 重打包摘要相同；禁网 Linux 容器仅挂载解包文件，导入及 `--help` 通过，未挂载仓库或凭据。
- 113 项定向测试通过、0 失败、0 跳过。PostgreSQL 为本机 Docker 临时库；执行 Python 为本机虚拟环境；来源、授权材料、HTTP 和用量回执均为**明确合成夹具**。不是目标服务器、真实 Google 登录、供应商或 Gemini 效果验收。
- 新增 19 项覆盖：单笔 JSON/证据/SSE 提交回读、同键零重发、双领取者竞争、跨 owner 拒绝、外发最小化、用途缺失/过期/错绑定/付费状态未知、两端点之间撤销、管理员/错库见证、预留计数不能下降、第二 policy 拒绝、402/超时/取消/usage 缺失、裸数字拒发而保留已知 usage、私有文件操作工具完整模拟检查/执行/回读。
- 其余 94 项为已有 Gemini、来源、交付绑定、本人用途、R2 与私有配置回归。未重复运行既有七组服务器模拟，也没有把它们计入本批。

测试及包回执：`r3-tests.xml`、`r3-tests.log`、`isolation-receipt.json`、`package-check.json`。早期 `scope-failure` 日志保留供诊断，已由最终通过日志取代，不计为当前通过证据。

## 真实单笔执行还未冻结的字段

本机提案选择既有 R2 平安银行 `CN/SZSE/000001`、2026-11-27 收盘记录。**实际 snapshot/capture、精确 wire、owner、角色、数据库见证、grant、policy 与批准窗口尚需在服务器内绑定，当前提案不可用于执行或请求精确预算批准。** 不用空值、示例 ID 或测试授权冒充这些对象。

服务器实测组合仍待补充：现有目标镜像 `sha256:b3c1c9ec80618e3139bd696bc6666b26578f210053993b9ab3b78bb759c42e05` 仅沿用 R2 的历史身份记录；本批没有在该镜像/服务器运行新包。禁网导入使用本机已有 `sha256:00880267e6ea54782023eb48c79ce931c85f428d33a472066034c15081a6bf85`，两者不可混为同一目标验收。

## 下一批操作顺序

1. 独立复验新固定包及权限清单；本机重跑：
   ```bash
   backend/.venv/bin/python HKNA/update_report/assets/ai-beta-r3-wiring-20261129/run_checks.py
   backend/.venv/bin/python HKNA/update_report/assets/ai-beta-r3-wiring-20261129/check_package.py
   ```
2. 只读取既有 R2 快照，服务器内生成精确 binding、用途及预算草案；核对适用条款与 Google 标准付费配置。所有账号、凭据标签、数据库配置、实际行情及模型正文留服务器。现有 R2 profile、任务、原 20 条及最终 27 条记录保持，不续源预算，不补采。
3. 将明确外发字段及新有限对象交用户批准；用途/预算/窗口未齐时，**不安装 SQL/角色、policy，也不发送 countTokens**。当前不存在获准的新真实执行命令。
4. 有效批准且候选独立复验通过后，在独立验收库安装明确的 003/006 及受限角色（先核对是否已有表，不能覆盖旧模型域）；通过受审安装函数登记唯一 policy。运行账号与安装账号分离，归档只读挂载、不提供审核发布入口。该私有操作工具需要 `archive.key` 核验签名，应限定本任务的文件访问，不能把它加入主应用；持有密钥本身不构成独立审核证明。
5. 同一固定包、受审镜像、只读 source_reader 连接及唯一模型库执行：
   ```bash
   python /fixed/scripts/run_ai_beta_model_case.py check --config /work/r3/config.json --output /work/r3/check-new.json
   python /fixed/scripts/run_ai_beta_model_case.py execute --config /work/r3/config.json --output /work/r3/execute-new.json
   python /fixed/scripts/run_ai_beta_model_case.py replay --config /work/r3/config.json --output /work/r3/replay-new.json
   ```
   这些是**批准后**容器内的入口示意，不是现在启动调用的授权。config 的环境变量名必须显式指向最小权限 DSN 和本任务 Gemini 凭据；不从应用 `.env` 自动回退。`PANXIAO_R3_HOST_IMAGE_SHA256` 须由受审宿主检查实际容器镜像后注入，单凭容器内自报该值不构成镜像身份证明。
6. 真实执行失败后只核账和回读，不重试或换 ID。独立核对真实来源→最小 wire→预留→Google 回执→答案/证据/SSE，并证明原键回读没有新增调用。模板降级、HTTP200、模拟通过均不能计为真实链路成功。

## 进度

计入第6次实际开发交付；累计6次、剩4次。R2 私有关闭结论沿用。R3 工程接线完成本机验证，真实闭环仍待用途、预算及目标验收；Beta50、网站、多账号、登录、两个交易日和发布门禁不升级。财报、全文、生产及其他模型调用仍关闭。
