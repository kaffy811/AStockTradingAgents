目前完成的工作汇总：

已完成

1. 按授权完成服务器内敏感盘点
- 使用固定版本的 `scripts/industry_runtime_inventory.py` 在现有生产服务器执行只读盘点，私有结果仅保存服务器：`/var/lib/tradingagents-acceptance/industry-inventory/snapshot-38f55a4f85bc.json`；目录0700、文件0600，不覆盖旧文件。
- 本机仅保存回执和路径，未导出配置值、凭据存在性、一次性 HMAC 标签、schema或预算元数据；没有读取业务记录、修改生产配置或请求供应商。
- 本机未读取盘点结果，**不能宣称账号绑定、生产预算及全局调用方覆盖已经通过**。单主机元数据也不能证明其他环境和轮换凭据受控；不同token不能证明不同供应商账号。

2. 固定本批9个代码文件
- 最终代码提交 `d350045034e9ce47910f14828212f7e1962d03c5`，基线 `10d149f765d495051f9f7b4efb882b737c61af0f`，隔离分支 `codex/industry-acceptance-preparation`。
- 源码：`/private/tmp/panxiao-industry-readiness-2yusq9nc/source`。核对9文件preimage后同步主工作区，未覆盖其他工作、未在主工作区批量提交。
- 生产盘点脚本在中间提交38f55a4与最终提交完全相同；最后修改只强化兼容镜像的全文/付费关闭校验及对应回归。
- [范围、源码摘要与补丁工件](/Users/kaffy/Documents/TradingAgents/HKNA/update_report/assets/industry-readiness-20261117/scope.json)

3. 补齐预检与镜像运行命令
- 新增只读预检：固定清单原始SHA、有限窗口、请求计划、私有归档、正式profile结构、独立范围文件和服务器私有盘点。缺材料明确blocked，不预留预算、不发送、不签发采集或生产放行。
- 修正 `backend/Dockerfile` 未复制新collector/预算管理命令的问题，补入预检和关闭模式启动器；未改依赖锁文件。
- 构建同一提交的candidate和compatibility两张本机镜像。compatibility强制v1读取、财报/全文/付费关闭及模型密钥为空，并保留j4预算代码。
- **镜像是acceptance-only衍生物，不是生产发布镜像；兼容模式不是旧代码回切。** 依赖基底008802…与现网6b8c…不同；锁文件一致仍不足以证明生产等价。
- [镜像固定摘要](/Users/kaffy/Documents/TradingAgents/HKNA/update_report/assets/industry-readiness-20261117/images.json)

4. 最终候选本机独立环境演练通过
- **263项相关测试通过、4项已知港美股基线断言明确排除、7条警告**。新增9项测试，不将排除项或先前失败调试运行计作通过；没有宣称全后端或前端全量通过。
- 无外部网络Docker、真实隔离PG16和私有socket：空审计表升级j4→降级i3→再升级通过；存在运行审计后降级被明确拒绝，未破坏审计。
- 实际Linux子进程存活拒绝接管，终止回收后可确认死亡；冷却期先实测拒绝，再仅用测试repository时钟+11分钟验证恢复及旧token拒写。**没有等待实际十分钟，不是ECS跨namespace或整机恢复验收。**
- 同一候选两镜像之间回读相同轮次、相同答案和v5证据，跨合成账号拒绝；使用替代认证，不是Google或真实代理切流/回切。
- 本机临时容器及三份合成数据库/状态卷已清理，镜像保留。API为amd64、数据库为arm64，存在本机仿真。
- [263项回归日志](/Users/kaffy/Documents/TradingAgents/HKNA/update_report/assets/industry-readiness-20261117/postgres-regression.log) · [进程恢复记录](/Users/kaffy/Documents/TradingAgents/HKNA/update_report/assets/industry-readiness-20261117/linux-process.log) · [兼容回读记录](/Users/kaffy/Documents/TradingAgents/HKNA/update_report/assets/industry-readiness-20261117/compat-replay.log)

5. 继续保持不能直接部署
- 未执行真实采集、生产迁移、预算政策审批、权限授权、模型调用或生产部署；未修改两个v2及财报/全文/付费关闭配置。
- 真实production profile、独立原件/映射、账号全局覆盖、有限真实执行清单、ECS恢复/回切、真实登录、负载、交易日历时效和两个真实交易日仍待验。
- 新代码预算未配置会拒绝全部Tushare调用，即使v2关闭；不能直接覆盖现网以求数据恢复。
- [技术说明与下一批材料要求](/Users/kaffy/Documents/TradingAgents/docs/industry-acceptance-readiness-2026-11-17.md)

---
下一步：你需要操作

第一步：由授权运维在服务器内核对私有盘点。
- 核对所有同账号调用方、旧镜像、其他环境及轮换凭据；确认唯一权威账本、schema和有效政策。敏感结果继续只留服务器，不下载到本机或提交仓库。
- 本次仅保存盘点，不代表已经授权修改预算、升级生产镜像或启动采集。

第二步：补齐真实来源材料和有限执行清单。
- 在服务器私有目录固定production profile、独立沪深北原件与成员映射、归档密钥、审核记录；明确真实日期、收盘窗口、固定镜像、最大请求数、硬时限及停止条件。HMAC及同源一致性不能替代独立范围核验。
- 按技术说明运行预检，输出也留服务器。预检不会发放批准；材料不齐不得改为测试permit或降低覆盖率。

第三步：按同一最终生产候选完成真实验收，之后再决定部署。
- 先建立支持j4和预算边界的生产等价候选及兼容回切镜像，完成目标Linux恢复、负载和代理回切；不降级审计数据。
- 再经批准执行有限采集→九行业质量报告→影子发布→真实登录新对话/证据回读→两个交易日观察。
- 本机复跑入口：[reproduce-local-docker.py](/Users/kaffy/Documents/TradingAgents/HKNA/update_report/assets/industry-readiness-20261117/reproduce-local-docker.py)，前提是固定本机镜像仍在、Docker可运行、源码路径正确；只使用合成数据，不能替代上述真实验收。
