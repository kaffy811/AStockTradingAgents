目前完成的工作汇总：

已完成

1. 完成正式来源的本机只读适配层，未接入生产。
- 新增backend/app/ai_engine_v2/published_sources.py，实际调用既有ArchivedInputAdmission回读签名归档，对照发布事件、原始输入、整批行情、行摘要、版本和时点；数据库哈希重算不能替代原件验证。
- 只读REPEATABLE READ短事务取一致视图，归档复算前释放连接。撤回、换版、缺原件、错误交易所、越权或时点不合格均拒绝，不静默选择别的旧批次。
- 用途审核记录绑定账号、owner、环境、接口和有效期，引用实际审核文件摘要。用户的账户及网站展示确认已完成，不重复索取；签名只证明记录和内容，不能独自证明法律范围、供应商真值或完整性。
- 输出仅为不可变收盘来源行，保留每字段单位、名义价和原始摘要；source_time为空、freshness未知，不冒充实时。完整数据包/事实许可/主应用接入仍未交付，不能称已完成正式数据生产准入。

2. 完成服务器实际只读核验，完整敏感材料留服务器。
- 新增scripts/ai_v2_source_readiness.py：短只读数据库查询、调度白名单路径提取、有界归档/协议候选搜索、私有追加式文件。不会采集数据、签发profile、改开关或续预算。
- 实测行业V2采集记录0、发布记录0、共享日线批次1；两个V2开关关闭，共享预算当前有效。共享批次存在不等于通过本适配器准入。
- 数据库核验：/var/lib/tradingagents-acceptance/ai-v2-source-inventory/db-readiness-15985eae814c45619b1eddafe6b0e5f1.json。
- 文件核验：/var/lib/tradingagents-acceptance/ai-v2-source-inventory/source-files-53737f455d364b0682fecc4176b89373.json。
- 在/opt/tradingagents、/var/lib/tradingagents-acceptance、/home/admin，深度7、上限60000文件的命名搜索中，未找到raw/receipt/bundle摘要命名归档或Tushare命名协议候选，未触发数量截断。不将限定搜索结果写成整机不存在。1条调度材料入口不证明collector正常运行。
- 预算明细、账号映射和原始任务配置仅服务器保存，本机仅计数、路径和非敏感布尔回执；未导出用户/对话记录、密钥或预算细节。生产无业务/Schema写入，仅追加管理员私有审计文件。

3. 核对公开协议与接口，明确剩余材料。
- 已阅读Tushare公开服务协议405与权限说明290；公开通用许可描述个人、非商业用途，不能单独替代盘晓网站展示的具体授权文件。用户已确认状态保留，具体协议及补充授权文件的范围核验仍待完成；未自行否定用户确认或签发法律放行结论。
- 核对stock_basic、index_member_all、suspend_d官方字段/权限文档。逐接口有效性仍需对应账户实际材料与真实回执，未调用供应商数据API、购买权限或改变授权。
- 主数据沿用此前服务器固定的5598条CN/stock投影及摘要，未重新导出；上市/退市日期、历史来源及SZE规范映射仍待审核。该投影不是已准入的历史主数据版本。

4. 完成本机回归、契约核对及独立复验交接。
- 后端136通过、0跳过、无警告，其中69项真实本机隔离PostgreSQL；新增19项来源适配PG测试、2项盘点安全测试，原115项保留复跑。参考合同另34通过，去重170项。
- 测试供应商响应及协议明确为合成材料，数据库及私有签名归档为真实隔离运行；不计为供应商验收或120条真实应用。原新增恢复19项开发回归本轮通过，外部独立复验仍待完成，不以自测代签。
- 12份Schema/OpenAPI内存重算一致，未重写导出。CI已加入新测试及实际来源依赖，但托管CI本轮未执行；前端未改/未重跑，不重复计入历史测试。
- 接入既有来源模块时发现analysis_report.py有同名重复validate_market，仅删除被遮蔽定义，保留实际生效规则，消除导入警告。
- 工件：HKNA/update_report/assets/ai-engine-v2-official-source-adapter-20261124/。包含136项和34项日志、12份契约核对、服务器非敏感回执、公开文档核验记录、源摘要、verification.json和更新后的120条计划。
- 120条执行仍为0、候选未冻结；缺证据门禁实跑exit1，未生成虚假observations或通过记录。本轮无部署、生产迁移、供应商数据API或付费模型调用，无预算/能力开关变更；V2继续不接生产。

---
下一步：你需要操作

第一步：由独立复验方检查本批来源适配及前批恢复代码。在仓库根目录使用已有本机私有PG运行包复跑：

```bash
bash HKNA/update_report/assets/ai-engine-v2-official-source-adapter-20261124/run-local-postgres.sh
PYTHONPATH=backend backend/.venv/bin/python -m pytest -q docs/ai-engine-v2/reference/test_contracts.py
```

第二步：开发继续在服务器定位具体协议/补充授权文件及真实归档，核对主数据日期、规范映射和分类版本；形成可审核的正式profile及有限采集清单。已有用户确认无需重做，不补造未留存的旧原件，不自动购买或执行采集。接口、单位和适配边界见docs/implementation/ai-engine-v2/official-source-adapter.md。

第三步：真实输入通过准入、独立复验及主应用适配完成后，再冻结同一候选，按本批application-execution-plan.json执行120条真实应用及登录/多轮/证据回读/负载/回切/交易日验收。当前只交付本机来源适配和实际只读盘点，不因测试数量恢复V2、财报、全文或扩大付费能力。
