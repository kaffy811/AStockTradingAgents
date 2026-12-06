---
目前完成的工作汇总：

已完成

1. Chatbot P0 修复：标的、数值证据和出站正文
- 新增 `backend/app/agents/chat_skills/security_context.py`：Pydantic校验唯一证券，拒绝歧义、显式代码与上下文冲突、错误后缀；异动技能删除默认688146，解析失败立即澄清。
- 新增 `backend/app/agents/numeric_narrative_guard.py`：通用模型自由文本中的未结构化数值分句保守省略，覆盖风险段；删除旧的全文数字子串/百分号匹配授权。工具数据区继续展示，财报专用与EOD链保留现有机制。
- FinancialAgent和SSE不再外发原始模型delta或reasoning；仅发送最终正文，嵌套废弃稿不进入最终结构化字段。
- 修复既有前言清理误删第一节研究摘要的问题。

2. 证券代码、工具、审核与确认状态
- 修复Chat/Tushare/财报上下文/layered fallback中920号段的BJ后缀；未知代码不再伪装解析成功。
- ToolRegistry根据result.ok报告真实成功/失败。
- 多Agent前审核异常阻断；后审核异常不发布原始研究结论。
- 动作返回ok/error，失败标failed；未知动作明确拒绝；确认读取加行锁。

3. 会话隔离、缓存、限流与记忆事务
- 独立问财报接JWT；服务端按用户绑定会话ID，Redis哈希完整会话标签，内置面板发送Bearer令牌。
- 带session答案不读写共享答案缓存，无会话缓存键包含top_k且换用safe-v2命名空间。
- 轮换客户端session不再刷新限流额度；不直接信任转发IP头；Redis异常返回503和Retry-After，拒绝昂贵生成。
- SSE编排推迟记忆写入；助手消息和结构化记忆在同一短事务保存，严格写入失败传播并回滚。
- 严格记忆读取加行锁；CAS原始元数据深拷贝，避免嵌套字典原地变更破坏比较快照。
- 摘要降为不可信user数据，保留唯一系统政策消息；流式模型设置现有max_tokens配置。

4. 测试、文档与兼容行为
- 新增 `backend/tests/test_chat_review_hardening.py`，覆盖错误股票、数字借用与风险段、未审核流出、登录隔离、键碰撞、缓存绕过、限流故障、记忆回滚、状态传播等行为。
- 旧测试更新为安全契约；行业技能正向用例改用当前来源策略允许的热度排行输入，负向用例验证不批准的来源被拒绝；未放宽生产来源策略。
- FinancialAgent单元测试缺省行情/K线/新闻均mock，避免意外真实联网；超时测试缩短测试预算，仍验证真实取消路径。
- 后端定向33文件：618 passed，53 warnings；模型客户端8 passed；合计626 passed。
- 前端5文件105 tests passed；`npm run build`通过（保留既有Vite弃用及大包提示）；`git diff --check`通过。
- 新增 `docs/chat_hardening_2026-11-06.md` 和验证JSON；旧C10能力清单标记为历史文档。
- 所有结果来自包含原有未提交修改的工作区，不等于全仓或生产验收；未部署、未提交git、无数据库表结构迁移。

5. 本批仍未完成的内容
- 完整PIT/披露修订与复权快照、不可变证据持久化与回放、跨用户全局预算/分布式并发、端到端deadline及同步供应商流释放。
- 本批数值策略是保守收缩，不是fact/claim级量化能力的最终实现；非数值事实、提示注入和PII仍需要专项评估。
- PostgreSQL多连接竞争、真实模型和数据源、重启恢复与生产负载尚未实测；SSE严格事务不执行可选摘要任务。

---
下一步：你需要操作

第一步：本地复核变更与修复边界。
- 仓库：`/Users/kaffy/Documents/TradingAgents`
- 阅读：`docs/chat_hardening_2026-11-06.md`
- 完整测试命令与文件指纹：`docs/chat_hardening_2026-11-06_validation.json`
- 快速回归：`backend/.venv/bin/python -m pytest -q backend/tests/test_chat_review_hardening.py`

第二步：准备运行环境后再更新前后端服务。
- 本批未替你部署。独立问财报调用方必须发送`Authorization: Bearer <access_token>`；内置ReportChatPanel已适配。
- 开启问财报限流时确保Redis健康；Redis不可用预期返回503，不应关闭安全限制来规避故障。
- 旧答案/记忆缓存按原TTL过期，无需清库；旧短期追问上下文不跨入v2命名空间。

第三步：用隔离测试用户做真实环境验收，再推进下一批。
- 验证登录、同股票两轮SSE追问、不同用户相同会话标签、Redis中断、动作失败、重复确认与重启恢复。
- 下一批优先建立类型化fact/claim契约、研究截止时点与不可变证据存储，再补全局预算和真实并发验收。
