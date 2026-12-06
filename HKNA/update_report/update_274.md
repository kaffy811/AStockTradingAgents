目前完成的工作汇总：

已完成

1. 固定第三批本机代码
- 提交 `10d149f765d495051f9f7b4efb882b737c61af0f`，分支 `codex/industry-collector-ledger`，基线 `74bf671150b6b7f7a4cd4dabbedaab93c5d9f06a`。
- 25个限定文件、2838行新增/46行删除；已核对所有旧文件preimage后同步主工作区，没有提交或覆盖其他工作。
- [技术说明及操作边界](/Users/kaffy/Documents/TradingAgents/docs/industry-collector-ledger-local-2026-11-17.md)

2. 账号共享预算与出站收敛
- 新增PostgreSQL账号/凭据/有限政策/请求/追加结果/运行事件六表及ORM元数据。预留、日额度、跨午夜滚动分钟额度、请求ID幂等在同一短事务中完成；只有明确提交成功才发送。
- 超时、取消、确认丢失保留历史计数，不退款；已登记限流失败才能显式重试，未知请求停止核对。结果追加，不能覆盖已确认终态。
- 旧同步HTTP、原SDK业务方法及新归档客户端已接同一账本；市场同步、热股、旧shared_daily、估值探测、chat_source_sample复用公共边界。SDK不再构造独立出站或写token文件。
- 两独立进程、混合同步/异步/原SDK入口、凭据轮换、提交失败/提交确认丢失均已本机验证。
- **真实账号身份、其他进程/旧镜像/不同环境仍未盘点。** 同一真实账号必须统一到同一权威库及正确scope；不能在另一个隔离库重新开户分出额度。当前不能宣称生产全账号覆盖已通过。

3. 有限collector与恢复
- 新增可执行collector：固定清单/镜像身份/schema、同日窗口、最大请求数、硬期限、正式准入器、私有归档及独立范围材料；默认只列计划，不接受测试permit，不自动promote。
- worker身份、期限、manifest、预算根和运行上限与run原子登记，关闭提交确认丢失的无归属窗口。
- 稳定slot请求ID恢复已完成回执；未确认结果不重发。续租、取消、硬超时、同namespace进程死亡确认、旧token拒绝新额度/checkpoint已实现。
- 休市只查日历；明确成员失败可隔离单行业；共用输入失败整批停止。九个合成行业可封存候选，局部失败时保留八行业；没有打开生产head。
- 同步旧调用的取消是协作式：预留期间取消会阻止后续发送，在途请求可能已被对方接收并仍计数；不能承诺撤销供应商处理。
- namespace不可观测/跨主机时拒绝死亡确认；目标Linux容器/整机恢复未验收。当前恢复限定同一固定清单和窗口，跨窗口不自动延时或扩额，封存候选跨窗口移交亦未放行。

4. 验证与重要部署前置
- **254项相关后端测试通过**；另有**4项旧港美股断言**在旧基线与本候选分别复现失败，明确deselect且保留两份失败日志，不计作通过。A股代码转换函数AST未变。
- 新增30项用例，其余为既有相关回归；使用替代HTTP、合成profile/独立映射、真实临时PG17及/proc夹具。不是实际供应商、真实Google账号或目标环境验收。
- 限定模块静态检查通过；增量迁移离线SQL、隔离空库往返及有数据拒绝降级通过。前端本轮未改，未宣称全站/全后端全部通过。
- schema为 `i3d4e5f6g7h8 → j4e5f6g7h8i9`。预算未配置时，**新代码所有Tushare请求都会拒绝，即使v2关闭**；必须先完成授权政策/同账号调用方核验，不能直接拿本提交覆盖线上。
- 旧i3/h2镜像可能不接受j4；回切需要支持j4及预算边界的兼容镜像，不能破坏性降级审计数据。
- **本轮未连接生产、未部署、未执行真实采集或额度审批、未分配账号权限、未调用付费模型。两个v2开关及财报/全文/模型关闭配置未改动。**
- [固定范围与摘要](/Users/kaffy/Documents/TradingAgents/HKNA/update_report/assets/industry-collector-ledger-20261117/scope.json)
- [回归日志](/Users/kaffy/Documents/TradingAgents/HKNA/update_report/assets/industry-collector-ledger-20261117/postgres-regression.log)
- [基线失败核对](/Users/kaffy/Documents/TradingAgents/HKNA/update_report/assets/industry-collector-ledger-20261117/baseline-comparison.json)
- [合成九行业质量工件：非真实验收](/Users/kaffy/Documents/TradingAgents/HKNA/update_report/assets/industry-collector-ledger-20261117/synthetic-nine-sector-quality.json)

---
下一步：你需要操作

第一步：独立复核同一固定候选。
- 核对25文件摘要、源码补丁、状态恢复与预算边界；在 `/private/tmp/panxiao-industry-collector-f_gci2ih/source`、依赖和本机PG17二进制就绪时，运行 `bash /Users/kaffy/Documents/TradingAgents/HKNA/update_report/assets/industry-collector-ledger-20261117/reproduce-local-pg.sh`。脚本拒绝部署.env，不接受生产连接。
- 四项基线断言的失败日志分别保留，不能用“254通过”替代全部测试或业务可用性。

第二步：准备真实验收材料与有限授权，保持关闭配置。
- 提供并审核production profile、独立证券/成员范围原件及映射、服务器私有归档与密钥路径；不在聊天中提供密钥。
- 盘点同账号所有调用方和真实key归属，确定同一权威账本；停止/升级仍可能绕过账本的旧生产者。没有完成前不得执行受控采集。
- 冻结明确日期/窗口/请求上限及同一清单的原始文件SHA和canonical hash；政策登记必须由现有运维权限明确审批，本轮未审批。

第三步：后续再进行真实受控验收及部署。
- 真实请求数应区分已预留、已确认响应和未知，保存错误分类、原始摘要、独立范围核对与九行业质量报告，不能用合成工件代替。
- 验证目标Linux namespace死亡确认/恢复，再推进shadow发布、真实登录、证据回读、负载、j4兼容回切与两个真实交易日；交易日历时效/readiness仍须继续补齐。
- 在上述材料/验收未完成前，不打开两个v2开关、不恢复财报/全文/付费模型、不生产部署。
