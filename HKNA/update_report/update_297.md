目前完成的工作汇总：

已完成

1. 按suggest37继续完成一条来源到业务答案的私有接线。
- 新增source_packets.py：实际归档准入后的收盘行→owner绑定StandardDataPacket→单证券名义收盘事实与模板许可→不可变PostgreSQL快照。同输入并发复用snapshot ID，短事务分配修订号，不占连接读取归档。
- 新增source_application.py，组合既有Chat API、runtime和唯一outbox；HTTP不执行worker，不回落旧调度，不调用供应商或模型。未注册app.main，不是生产入口已接通。
- runtime生成前及JSON/SSE/证据回放均校验owner、数据包、受控上下文与原始来源。归档重验在数据库连接释放后进行，原件丢失时不继续返回缓存数值。
- R37原受管单次零模型恢复与来源只读适配已在已测范围独立通过，不再列为待复验。本轮新增的数据包、时间契约和业务接线仍需独立复验；通用/付费恢复仍未交付。

2. 保留未知来源时点，避免以抓取时间伪造发布时间。
- 来源行补充真实的原发布流程验证时间。TimeBasis新增observed_close分支，仅允许固定版本、单交易日、CNY名义收盘事实和专用谓词，源事件/发布时间必须为空。既有默认分支仍要求已知来源时间，其他指标不能借用此例外。
- 共享证据核验和最终Guard均保留缺时点限制，普通实时报价模板不能替代收盘模板。接口日期只接受带时区ISO格式，不以数字/布尔值默认为时间戳。
- 当前收盘切片只输出partial、unknown freshness/trading status和disabled model；正文明确不能作当前实时价。1/1仅为单证券记录覆盖，不代表行业或全市场。
- 此切片不能代替行业、排名、消息、财务或综合研究；没有新增或扩大这些能力声明。

3. 继续核对实际采集配置，整理材料与任务对照。
- 本轮通过现有Workbench只读检查5个运行容器的进程、指定命名挂载及root cron，当时未发现活动collect_industry_v2.py命令或对应root cron项，指定命名挂载匹配0。
- 此结论不覆盖其他用户、调度器和通用data挂载，不能断言整机没有原件或任务。未重新查询数据库；行业运行/发布为0仍引用update_295的保存记录。
- 新增服务器私有审计：/var/lib/tradingagents-acceptance/ai-v2-source-inventory/source-runtime-933595002dc044668738ef14f2e598a1.json。配置/进程路径元数据仅留服务器，本机仅回执计数和路径。
- material-task-map.json分别列出具体协议、接口有效期、主数据日期/SZE映射、分类profile、独立范围、原始响应/回执和所阻断任务。账户及网站展示授权用户确认已完成，不重问、不索取Token；具体材料尚未完成准入。

4. 验证与交付材料。
- 后端152项通过、0跳过、无警告，其中85项真实本机隔离PostgreSQL；新增16项收盘接线回归。参考合同另34项通过，去重186项。
- 原样复跑R37的5项新增反例和R34/R35的5项原探针，共10项通过；保留旧报告/日志，不将重跑写成对本轮新增代码的独立签核。
- 新回归覆盖ASGI HTTP/SSE→快照→单次提交→JSON/证据/断线回放、并发幂等、伪造前端价格、跨owner借用、修改数据包后重算摘要、原件丢失、无正式适配器拒绝，以及未知时间/普通模板混用。供应商、协议与认证均为合成替代，不计真实来源/登录验收。
- 更新EvidenceContext及新增QuoteSnapshotRequest Schema，12份Schema加Chat OpenAPI共13份一致。CI纳入接线测试及导出漂移检查，托管CI本轮未执行。前端未改/未重跑。
- 工件：HKNA/update_report/assets/ai-engine-v2-r37-source-application-20261124/；说明：docs/implementation/ai-engine-v2/r37-source-application.md。
- 当前仍0/120、候选未冻结；缺证据门禁实跑exit1，未生成假observations。无部署、生产Schema或业务写入、模型/供应商数据API调用、预算/角色/开关变更；仅服务器追加私有审计文件。V2继续不接生产，财报/全文/付费决定不变。

---
下一步：你需要操作

第一步：独立复验本轮数据包、条件时间契约、受控模板及私有接线。已有本机PG运行包时，在仓库根目录执行：

```bash
bash HKNA/update_report/assets/ai-engine-v2-r37-source-application-20261124/run-local-postgres.sh
PYTHONPATH=backend backend/.venv/bin/python -m pytest -q docs/ai-engine-v2/reference/test_contracts.py
```

第二步：开发按material-task-map.json继续定位实际协议/补充授权与原件回执，补主数据和分类范围，形成正式profile及有限采集清单。不能用合成审核文件或一次用户确认自动生成正式来源材料；没有历史原件就记录缺项，不补造、不自动采集或购买。

第三步：正式输入在私有切片验收通过并补齐其他任务后，再冻结同一候选，执行120条真实应用及真实登录/多轮/负载/回切/交易日观察。当前不因新增接线或测试数量将V2切入生产。
