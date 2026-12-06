目前完成的工作汇总：

已完成

1. 行业数据链路 v2 本地发布核心
- 按 [行业数据链路规格](/Users/kaffy/Documents/TradingAgents/docs/industry-data-chain-development-spec-2026-11-17.md) 优先实现三处核心约束：无合格一级行业不发布；同日修复创建新 revision；行业样本不复用热股 ST 筛选。
- 新增纯质量函数、七表和增量迁移、repository、只读快照服务；13 个文件、1580 行新增。没有覆盖旧 shared_daily 批次或历史证据。
- 固定源码提交 `fe29fa614373c6bdf2da12f673c0625b2286b982`，分支 `codex/industry-publication-v2`，基线 `ada003f8bd896b77130c7353893f6ddb7b4ae3db`，保留已验证前端改造。
- 已对四个修改的旧文件核对基线内容，安全同步 13 个文件到主工作区；未提交主工作区其他改动。

2. 输入校验、封存、发布与恢复
- 固定九个 SW2021 L1，二级半导体不混榜。成员身份/有效期/交叉、同日数值、OHLC、源昨收与涨跌幅、完整性标记均参与准入；覆盖与统计使用同一有效样本。
- Decimal 计算，覆盖按原始分子/分母校验，89.96% 即使显示 90.0% 仍拒绝。新增 change 容差尚待真实供应商样本核验，不能据此直接启用。
- 同请求 ID 幂等，跨日期冲突返回领域错误；三次尝试及十分钟间隔，过早请求和重放不消耗新次数。过期租约需明确确认旧进程停止，旧 fencing token 拒绝继续写入。
- 发布指针使用 CAS 与追加式事件同事务提交；提交失败整体回滚，取消竞争返回明确终态；输入、发布、事件不可变；输入哈希可从存储版本复算。
- `h2c3d4e5f6g7 → i3d4e5f6g7h8` 离线 SQL 和隔离库验证通过。有数据禁止破坏性降级；旧镜像与新 schema 的真实兼容回切仍未验收。

3. 聊天与历史证据
- v2 读开关开启后只读封存发布，不在提问时全量计算或补采；v2 缺数据不回落到旧表。两个新开关默认关闭。
- v5 batch_id 映射不可变 publication ID，input_hash 和实际 promote 时间绑定同份发布；不增加 v5 未知字段。
- JSON/SSE、同键重放、证据展开、会话历史、发布撤销后的旧证据及跨账号拒绝均在隔离数据库中验证。
- readiness 补充发布 ID、revision、目标九行业、实际有效数量和日期；服务器私有 raw_ref 不进入公开证据。

4. 验证与交付边界
- **92 项后端测试通过、0 跳过**：44 项新增质量/事务/API 用例，48 项相关旧链路回归；其中事务/API 使用真实临时 PostgreSQL 17、合成录制输入和替代认证。6 项警告来自既有重复 validator、crypt 和 utcnow 弃用。
- 增量升级/降级离线生成 SQL 通过；隔离库空库迁移往返、有数据拒绝降级通过。前端本轮未改，不复用此前数量冒充本轮前端验收。
- **未连接生产，未部署，未采集真实数据，未调用付费模型，未修改长期调度；财报与全文生成保持原有关闭设置。** 本轮完成的是 v2 本地核心，不代表线上行业数据缺口已修复或全部十项任务完成。
- `verification_ref` 目前是受信任录制合同字段，尚未接入真实归档验证；不能对外接受任意 JSON 并视为可信事实。交易日历 freshness、最新失败阶段也未完整实现，仍保留明确命名的四自然日兼容策略。
- [实现范围与后续任务](/Users/kaffy/Documents/TradingAgents/docs/industry-publication-v2-core-2026-11-17.md)
- [源码范围及验证清单](/Users/kaffy/Documents/TradingAgents/HKNA/update_report/assets/industry-publication-v2-core-20261117/scope.json)
- [回归日志](/Users/kaffy/Documents/TradingAgents/HKNA/update_report/assets/industry-publication-v2-core-20261117/postgres-regression.log)

---
下一步：你需要操作

第一步：继续真实来源准入和 collector 开发，不先改生产开关。
- 具体清单见实现说明第六节：供应商响应结构/错误分类、私有原始归档及摘要、可验证完整性、主数据/分类/成员、账号共享请求预算、真实 collector、租约续期及运行恢复。`INDUSTRY_PUBLICATION_READ_V2_ENABLED=false`、`INDUSTRY_COLLECTION_V2_ENABLED=false` 保持默认。
- 固定源码目录 `/private/tmp/panxiao-industry-v2-s053d36s/source`；本轮工件在 `HKNA/update_report/assets/industry-publication-v2-core-20261117/`，仅有录制输入内部接口，尚无可用于生产的新增采集命令。

第二步：独立复跑本轮本地核心。
- 在固定源码、依赖和本机 PostgreSQL 二进制就绪后，从源码根目录运行 `bash /Users/kaffy/Documents/TradingAgents/HKNA/update_report/assets/industry-publication-v2-core-20261117/reproduce-local-pg.sh`；这是本机临时数据库脚本，不接受生产连接。请同时阅读工件 README 的机器依赖。
- 审核 migration、CAS/审计、源证据准入缺口及 v5 兼容；测试数量不能替代业务签核。

第三步：代码与来源链路补齐后再冻结部署候选。
- 使用同一固定镜像和发布清单完成影子采集、真实九行业覆盖/数值/时点核验、目标登录/证据/刷新、负载及兼容回切，再连续观察两个真实交易日。
- 不重新开放财报、全文生成或模型调用；不沿用不兼容的 h2 旧镜像作为未经验证的回切目标；不删除旧批次或用降低覆盖率换取放行。
