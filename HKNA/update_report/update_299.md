目前完成的工作汇总：

已完成

1. 修复R38-01交付元数据绑定缺口。
- 新增backend/app/ai_engine_v2/delivery_contract.py，提交前与_verified回放共用同一确定性交付合同。
- 状态与可信packet对应，完整coverage与服务端context对应，任务ID/完成度/原因码及renderer/template版本精确核对；当前零模型报价切片无动作，action_ids必须为空。
- 轮次表的model_status、answer_completeness也与packet核对，不能用“两个错误存储字段一致”替代来源正确。
- 当前正常fixture完整回答、正式适配形状的部分收盘回答及版本标识保留，不改写旧答案，不扩大执行能力。

2. 统一JSON、证据、SSE及提交前的拒绝行为。
- 结构合法但与合同不符时稳定返回503 / ANSWER_DELIVERY_BINDING_FAILURE。
- SSE在首次事件前拒绝，不先发金融答案；同键POST回放不创建新轮次或重复调用。
- 提交前不符时保留失败状态，不提交答案、answer_committed或done。合同无数据库或外部I/O，不改变原一致读取、原件核验或锁序。

3. 原样复现、修复后重跑及永久回归。
- R38原6项探针字节不变，修复前4失败/2通过，修复后6通过。原4类错误状态/覆盖/动作均在status、evidence、SSE及隔离HTTP拒绝，HTTP为503且无金融事件。
- 新增backend/tests/test_ai_engine_v2_delivery_metadata.py，共15项：11项回放故障、4项提交前故障；补充任务、原因、版本以及轮次与答案同时改错的完成度/模型状态。
- 后端167项通过、0跳过、无警告，其中100项真实本机隔离PG；参考合同另34项通过，去重201项。此前原10项探针也通过；原6项与10项单列，不重复计入基线。
- 公共Schema/OpenAPI仍13份并保持一致，未覆盖导出；CI纳入永久测试，托管CI未运行。前端未改/未重跑。
- 故障注入只在一次性隔离库绕过不可变约束，不代表普通用户可经网页改库或未许可动作已执行；未修改生产约束。

4. 保存交接材料，保持发布边界。
- 说明：docs/implementation/ai-engine-v2/r38-delivery-binding.md。
- 工件：HKNA/update_report/assets/ai-engine-v2-r38-delivery-binding-20261124/，含修复前后日志、167项基线、34项参考、原10项探针、13份契约核对、源摘要及verification.json；未覆盖原审阅材料。
- 本轮修复待独立复验，不代签关闭R38-01。正式来源/协议/profile、其他任务、真实登录/负载/回切/交易日仍未完成，120条仍0、候选未冻结。
- 本轮无生产访问、部署、迁移、业务或配置写入、供应商数据API/付费模型调用、预算或开关变化；V2继续不接生产，财报/全文及付费能力保持原边界。

---
下一步：你需要操作

第一步：独立复验修复后的元数据合同。已有本机PG运行包时，在仓库根目录执行：

```bash
bash HKNA/update_report/assets/ai-engine-v2-r38-delivery-binding-20261124/run-local-postgres.sh
python3 HKNA/update_report/assets/ai-engine-v2-r38-delivery-binding-20261124/run-original-probes.py
PYTHONPATH=backend backend/.venv/bin/python -m pytest -q docs/ai-engine-v2/reference/test_contracts.py
```

第二步：继续按update_297的material-task-map.json闭合具体协议、实际归档、主数据规范映射及正式profile。用户账户和网站展示确认保持已完成，不重问、不索取Token，不补造原件或自动采集。

第三步：专项复验及正式输入/其他任务接线通过后，冻结同一候选，实跑120条真实应用和目标环境验收。当前不得据本轮工程测试将V2接入生产。
