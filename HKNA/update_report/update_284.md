目前完成的工作汇总：

已完成

1. 完成《盘晓 AI 引擎详细技术规范与自动化评测方案》与附件核对。
- 路径：`docs/ai-engine-v2/盘晓AI引擎详细技术规范与自动化评测方案.md`。
- 读取 `/Users/kaffy/Desktop/PRDV2.pages`，与仓库PRD V2.0对照；注明章节编号差异。
- 覆盖六类意图、主数据消歧、多轮熔断、正反证、PIT、Token/调用预算、Schema、数值渲染、SSE与幂等、生产Prompt、Few-Shot、九场景120条验收及三阶段闸门。

2. 新增隔离的协议参考包，未改生产运行代码。
- `docs/ai-engine-v2/reference/`：Pydantic定义、校验/渲染器、示例生成器、用例矩阵生成器、门禁读取器与测试。
- `docs/ai-engine-v2/schemas/`：四份完整JSON Schema。
- `docs/ai-engine-v2/examples/`：两组完整Context/Output及渲染JSON；全部为合成夹具，默认校验拒绝合成数据发布。
- `docs/ai-engine-v2/prompts/`：完整System Prompt与独立Judge Prompt。
- `docs/ai-engine-v2/eval/`：九场景120条独立用例定义，保留原PRD六组配额。

3. 离线验证。
- 34项参考契约测试通过，包括假引用、对象串线、能力越权、未来证据、单位、Unicode/中文裸数字、反证/覆盖保留、覆盖门槛及排名端点。
- 参考代码修正了NFKC归一化会丢失罗马数字Number类别的问题；检查原字符与归一化结果。
- 两组完整示例通过Pydantic与校验渲染；120条矩阵数量与九类/原六组配额一致。
- Python 3.12，Pydantic 2.13.4，pytest 9.0.3；没有模型、Judge、行情供应商或数据库调用。
- 尝试本地token计数时发现tokenizer词表未缓存，下载因网络不可达失败；未取得实际token计数。文档明确要求部署前预置选定tokenizer并校验实际请求，未宣称预算适配已验收。
- 120条应用用例尚未实际执行，未提供虚构的全绿应用回执。未进行生产登录、负载、回切、真实交易日验收或部署。

4. 保持现有授权边界。
- 未修改生产开关、额度、业务数据、应用运行链路或已有历史证据。
- 财报、全文、回测、模型通道各自准入，本文不授权恢复或扩额。
- 未提交Git或覆盖已有未完成改动。

---
下一步：你需要操作

第一步：开发从技术规范按G1接入现有工程，优先完成主数据与上下文统一、服务端事实重装及安全交付。离线复跑：

```bash
cd /Users/kaffy/Documents/TradingAgents
backend/.venv/bin/python docs/ai-engine-v2/reference/contracts.py
backend/.venv/bin/python docs/ai-engine-v2/reference/build_examples.py
backend/.venv/bin/python docs/ai-engine-v2/reference/build_eval_matrix.py
backend/.venv/bin/python -m pytest docs/ai-engine-v2/reference/test_contracts.py -q
```

第二步：按 `docs/ai-engine-v2/eval/cases.json` 建立隔离应用夹具和API/DB/SSE/账本适配器，生成固定候选的真实回执；不可复制expected充当observed。运行：

```bash
backend/.venv/bin/python docs/ai-engine-v2/reference/eval_gate.py \
  --observations artifacts/ai-engine-v2/application-observations.json
```

第三步：补齐生产来源资格/PIT、真实行业发布数据、预算事务、实际token计数、负载/回切及交易日观察。G1/G2/G3分别取得回执后再审批对应能力；参考测试通过不构成部署批准。
