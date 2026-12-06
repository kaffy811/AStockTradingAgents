目前完成的工作汇总：

已完成

1. 推进 G1 首批意图与响应闭环。
- `chat_request_router.py` 扩展请求合同 v2：服务器工具注册表、不可变计划、任务列表及未知目标缺项。模型或输入不能增加工具权限；已知研究仍交由现有专用链路，未知目标先澄清。
- 修复“割肉还是补仓”“我该补仓吗”、订单定义与账户事实、亏损压力的对照；保留 PE/P/E、行业榜单、历史 K 线、消息、原件与来源治理回归。
- `chat_request_runtime.py` 提供有用的安全分析框架，讨论投资理由、集中度与资金期限；把用户描述明确当作自述，没有读取账户，不给个人买卖或仓位指令。
- “先说集中度”“那资金期限呢”“先看看投资理由”可以继续获得所选方法说明；普通问候与感谢不再重复欢迎菜单。无账户、交易或规则资料时保留准确能力边界。
- 仍为确定性规则，不是语义模型；没有实现或验收任意复杂问题的拆分。

2. 新增独立的任务结果合同，修复复合请求的部分交付。
- `chat_task_contract.py` 限制最多 8 项任务及其标识、原因码，拒绝额外字段和重复任务 ID。
- 分开 `execution_state=finished` 与 answered / partial / needs_clarification / unavailable / safety_reframed / out_of_scope。仅有文本、HTTP 200、工具执行结束或数据库轮次 completed 不等于原任务完成。
- 行情与消息各有结果；消息异常不吞掉有效行情，两项都不可用也不会标为部分完成。检索内容和用户文字不能扩大工具权限。
- `chat_service.py` 在公开投影与存储压缩中保留同一有界状态；损坏结构、空结果失败和失效任务不会被回读成已回答。未输出原始请求、提示或账户信息。
- 财报关闭入口和主聊天维护状态保留，新状态合同不能打开问财报或全文生成。

3. 修复连续会话的当前对象与历史提及混淆。
- PostgreSQL 连续会话测试发现：旧 `recent_symbols` 同时包含新旧股票，被当作当前对象时，切股后问“它”会误报多标的。
- `chat_memory.py` 新增 `active_subjects`，记录已确认的当前对象；`recent_symbols` 继续保留历史，不删除记录。多对象或标的冲突仍要求确认，不能取第一只股票。
- `conversation_memory_service.py` 优先读取当前确认范围，旧会话继续兼容原记忆；重新核验证券，不从助手正文推断。
- `chat_context_delta.py` 区分任务目标澄清与证券消歧，“继续”等普通澄清不会清空此前确认的标的。字段写入现有 JSON 记忆，无新增迁移。

4. 统一前端真实状态与评测口径。
- `researchFulfillment.js`、任务状态卡、`ChatThinkingMiniPanel.vue` 与 `ChatMessageList.vue` 分别展示分项结果、安全回应、待确认和未完成；不把安全回应或进度结束显示成“已完成分析”。中英文进度标题同步，财报下线说明保持优先。
- 本机能力接口增加合同版本及受限能力说明：语义模型未启用、账户/交易未连接、券商规则需要审核语料。queryable 仅表示可尝试查询，不承诺数据已合格。
- `eval_chat_request_contract.py` 按服务器注册表检查工具权限，增加任务结果统计。非空回答、安全转化与限制说明不提高 answered_task_rate。
- 六条作者示例中，1 条概念已回答、3 条安全转化、1 条账户查询不可用、1 条待澄清；这是状态计数示例，不是总体完成率或独立效果评测。

5. 最终本机验证与证据归档。
- 后端主定向回归 **861 项通过、0 跳过**，包含 7 个新增真实隔离 PostgreSQL 用例：JSON/SSE、同键回放、轮次与历史状态一致，以及确认标的→代词→方法追问→目标澄清→新标的→代词的连续流程。认证、行情及模型均为受控替代件，不是生产验收。
- 额外记忆回归 **95 项通过**；两组后端合计 **956 项通过**。
- 前端全量 **101 个文件、985 项通过**；生产构建通过，保留既有 Vite CJS 与较大分块提示。
- 旧路由作者回归 **182/182**，工具权限越界计划数 0；不是独立盲测准确率。新增 G1 对照及状态断言独立列在本轮测试文件。
- 工件：`HKNA/update_report/assets/chat-g1-response-contract-20261116/`，包含 21 份受影响文件快照、修改前文件、逐文件增量补丁、真实隔离数据库脚本、测试/构建日志、路由评测、无模型示例复现与 SHA256 回执。
- 补丁基于任务开始或该文件编辑前的混合工作区，不是直接对生产提交可套用的发布补丁。没有重置或提交混合仓库。

6. 验收与发布状态。
- 工程说明：`docs/chat-g1-response-contract-2026-11-16.md`，含 Mermaid 链路、任务状态映射、会话兼容与边界；原可用性规划同步为 G1 首批本机实施、整体待独立验收。
- G1 尚未独立验收通过。完整结构化语义适配、任意复合任务、全部旧研究状态迁移、独立千轮评测及真实供应商数据覆盖仍未完成。
- 本轮未访问服务器、未部署、未查询真实供应商、未调用付费模型、未改预算、未启动生产 worker。问财报与全文生成保持关闭；G2/G3 和财报原门禁不因本轮测试通过而放宽。

---
下一步：你需要操作

第一步：先按 `docs/chat-g1-response-contract-2026-11-16.md` 独立验收本轮原句、变体和连续会话。对照 `assets/chat-g1-response-contract-20261116/verification-receipt.json` 与 `authored-response-proof.json`，分别记录完成、安全回应、缺项和待确认，不用模型自评代替事实核验。

第二步：可在仓库根目录用空密钥复现六条示例及状态统计：

```bash
DATABASE_URL=postgresql+asyncpg://offline@127.0.0.1:1/offline SECRET_KEY=offline-g1-contract-tests GEMINI_API_KEY= DEEPSEEK_API_KEY= OPENAI_API_KEY= BROKER_POLICY_CORPUS_PATH= backend/.venv/bin/python HKNA/update_report/assets/chat-g1-response-contract-20261116/reproduce.py --output /private/tmp/chat-g1-replay.json
```

真实隔离数据库回归使用同目录 `private-db-validation.sh`，它依赖当前本机已准备的 PostgreSQL 测试程序；不得改成生产连接。前端在 `frontend` 运行 `npm test` 和 `npm run build`。

第三步：独立验收后再推进剩余 G1 规划与能力覆盖；若另行部署，须从明确生产基线隔离整合并保持财报关闭。当前不需要追加额度、恢复模型调用或重新授权账号。
