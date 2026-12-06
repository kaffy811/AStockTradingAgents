# 行业真实验收准备：私有盘点、预检与 j4 兼容演练

日期：2026-11-17。代码候选：`d350045034e9ce47910f14828212f7e1962d03c5`；基线：`10d149f765d495051f9f7b4efb882b737c61af0f`。

本批交付验收准备工具及本机演练，**不是生产部署、真实来源验收或采集授权**。两个 v2 开关、问财报、全文及付费执行保持关闭；没有登记生产预算、迁移生产库或发送供应商请求。

## 1. 生产敏感盘点只留服务器

按本轮明确授权，盘点在现有服务器内执行。私有结果为：

`/var/lib/tradingagents-acceptance/industry-inventory/snapshot-38f55a4f85bc.json`

目录 0700、文件 0600，不覆盖旧文件。本机只保存“已保存”回执和路径，不保存其配置、密钥存在性、一次性标签或 schema/预算元数据。盘点脚本摘要见 scope.json；在中间提交 `38f55a4f85bc` 与最终候选中内容相同。

脚本 `scripts/industry_runtime_inventory.py`：

- 必须指定私有输出，不提供直接输出盘点内容的正常 CLI 路径。
- Docker 运行及停止容器只保存允许字段。环境值、启动参数、cron 命令和连接字符串不落盘；凭据使用本次内存随机 HMAC 标签。
- 对已识别的运行中 backend/worker/collector 读取实际加载配置、限定文件摘要；数据库事务显式只读，仅核对版本、表存在性、凭据绑定及政策有效性等预算元数据，不读取业务记录。
- 标签只在同一次盘点内可比较。不同 token 不足以判断是否同一供应商账号；HMAC 不是账号归属证明。
- 本机没有读取该结果，因此**尚未判定生产账号绑定、共享权威库和政策配置是否合格**。也没有宣称覆盖其他主机、其他用户 cron、人工脚本、旧环境或凭据轮换。

后续由服务器内的授权运维核对实际账号归属及未受账本约束的调用方。不可为隔离验收在另一库为同一账号另开额度；不要将上述私有文件加入仓库或下载到本机。

## 2. 无发送能力的预检

`backend/scripts/industry_acceptance_preflight.py` 只检查材料，不预留额度、不请求供应商、不切开关，也不签发采集/生产放行。

```mermaid
flowchart LR
    A[服务器私有材料] --> B[固定清单与有限窗口]
    A --> C[归档、正式 profile 与独立范围文件]
    A --> D[只读运行盘点]
    B --> E[逐项预检结果]
    C --> E
    D --> E
    E --> F[人工核对与目标环境验收]
    F --> G[另行批准有限真实采集]
```

输入文件须归当前执行用户所有、无公开权限、无符号链接、大小受限。清单要求原始 SHA256 固定，按已有 CollectorManifest 校验日期、收盘窗口、版本、最大请求数和总时限。归档只校验签名/哈希、profile 结构及范围材料存在；**不将这些结果解释为原件真实完整或专业审核通过**。

默认无材料运行会明确 `blocked`；所有结果均含 `collection_approved=false`、`production_release_approved=false`。本批没有伪造可执行的 production profile、独立范围或未来执行窗口。

材料齐备后，仅在服务器私有目录内执行，例如：

```bash
# 以下是操作模板，不是已经批准的采集命令。
# 同一运行用户拥有这些 0700 目录和 0600 文件，路径不应公开。
/app/.venv/bin/python /app/scripts/industry_acceptance_preflight.py \
  --manifest /private-industry/manifest.json \
  --manifest-sha256 <已核对的原始文件SHA256> \
  --archive /private-industry/archive \
  --key-file /private-industry/archive.key \
  --inventory /var/lib/tradingagents-acceptance/industry-inventory/snapshot-38f55a4f85bc.json \
  --output /private-industry/reports/preflight-唯一名称.json
```

不得只把示例路径和占位符替换后就执行采集。先核对清单内日期、实际交易日、16:00 后的同日有限窗口、所有调用方的权威账本、正式 profile、独立原件、镜像摘要及明确批准人。窗口失效须停止并重新评审，不能自动延期或扩额。预检输出仍只保存在服务器。

## 3. 镜像与关闭模式

发现原 `backend/Dockerfile` 只复制旧采集命令，未包含新增 collector/预算管理命令。本批补齐四个运行脚本；依赖锁文件没有变化。

本机另构建两张 **acceptance-only** 镜像，均固定同一候选，详见 artifact `images.json`：

- candidate：同一代码及 j4 schema，关闭 v2/财报/全文开关，无模型密钥。
- compatibility：继承同一 candidate，启动前强制检查 v1 读取、全文/财报/付费开关全部关闭，以及运行命令存在；不满足则拒绝启动。

兼容镜像保留新账本代码并支持 j4，**不是退回旧业务代码**。目前没有证明旧 h2/i3 镜像能接管 j4，也没有执行代理切换或回切。

本机依赖基底为已缓存镜像 `00880267e6ea…`，不是现网 `6b8c07ab2fd7…`。其 uv.lock SHA256 与候选一致，仍不能证明与生产镜像、操作系统及部署配置等价。Dockerfile 标注 `org.panxiao.acceptance.only=true`；本批镜像不作为可直接切流的生产产物。

## 4. 本机验证范围

使用无外部网络的 Docker、PostgreSQL 16、私有 Unix socket、合成证券/账号和替代认证；API 为 amd64、数据库为 arm64，本机存在架构仿真。

- 空库升级至 j4、空审计表降至 i3、再次升级通过。
- 有运行审计后降级被 `PROVIDER_AUDIT_DATA_PRESENT_BLOCKS_DOWNGRADE` 拒绝，保留新增数据。
- 实际 Linux `/proc` 子进程存活时拒绝接管；终止并 wait 回收后才签发死亡确认。
- 实际冷却期内恢复被拒绝；之后**仅在测试 repository 注入 +11 分钟时钟**验证恢复及旧 fencing token 拒写，没有等候实际十分钟，业务限制未修改。
- candidate 提交答案后，compatibility 以相同轮次 ID 回读相同答案和 v5 证据；另一合成账号被拒绝。不是 Google 登录或目标代理演练。
- **263 项相关回归通过、4 项已知基线断言排除、7 条警告**；回归包含真实隔离 PostgreSQL、替代供应商响应；四项已知港美股基线断言仍明确排除，不计为通过。
- 缺材料预检明确阻断；兼容模式同时检查全文和付费开关。

日志和固定源码摘要位于 `HKNA/update_report/assets/industry-readiness-20261117/`。本机临时容器及三份合成数据卷已清理，仅保留验收镜像。没有执行真实供应商采集或付费模型调用。

## 5. 下一批必须补齐的材料

| 项目 | 当前状态 | 关闭条件 |
|---|---|---|
| 同账号调用方覆盖 | 私有盘点已存服务器，未导出内容；全局未确认 | 运维在服务器核对各主机/进程/旧镜像/轮换凭据，确认唯一权威账本并处置绕过入口 |
| 正式来源输入 | 未提供或未验收 | 固定真实 classification profile、沪深北独立范围原件、逐项映射、来源日期及人工审核记录；HMAC 不能代替 |
| 有限执行清单 | 未批准具体日期/窗口/上限 | 冻结固定生产镜像、同日窗口、账号政策、最大发送数和停止条件；重新固定两个 hash |
| 目标恢复及回切 | 本机局部演练通过 | ECS 实际 namespace/进程死亡可观测；j4 兼容镜像、生产等价负载、代理切换与回切通过 |
| 真实业务闭环 | 未执行 | 受控采集→九行业质量报告→影子发布→真实登录新对话→证据回读→两个交易日观察 |

已知生产风险仍有效：新预算代码在政策缺失时拒绝所有 Tushare 调用，不能认为关闭 v2 就不影响旧行情。先验收全账号预算及来源材料，再决定生产候选，不能用测试通过替代该前置。
