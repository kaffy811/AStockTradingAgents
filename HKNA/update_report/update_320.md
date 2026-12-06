目前完成的工作汇总：

已完成

1. **按 suggest46 交付 R3 本机接线；真实验收未完成。**
- 新增外部模型用途合同、受限目标预算与显式模型组合入口，复用既有轮次提交、证据、状态及 SSE。
- 固定单笔请求、幂等键、owner、来源快照和 wire 摘要；不接受换问题、换 ID 或借旧批准调用。
- 原本机预算地址限制保留；新目标适配检查实际登录角色、数据库见证及唯一执行域，不允许运行账号安装 policy 或降低预留计数。
- 具体设计、SQL、文件清单及操作顺序：[R3 接线交付说明](/Users/kaffy/Documents/TradingAgents/docs/implementation/ai-engine-v2/rounds/r3-private-model-wiring.md)。

2. **最小外发与失败保护已接通。**
- 模型只选择已经核验的收盘模板，实际价格由服务器渲染。不外发真实价格、自由用户问题、原始正文或个人账号字段。
- 用途缺失、过期、错绑定或标准付费依据未知，在网络前拒绝；两个网络入口分别再次检查。
- 402、超时、取消、用量未知保留预留并停调，不自动重发。已知供应商响应及 usage 保留供核账；模型文本被守卫拒绝时不能抹掉已发生用量。
- 本功能是受控模板选择，不能据此宣称深度分析、真实 Gemini 分析质量或网站可用性通过。

3. **本机定向验证 113 项通过，0 失败、0 跳过。**
- 新增19项包含权限、并发领取、用途门禁、失败停调、裸数字守卫、JSON/证据/SSE，以及操作工具的检查→模拟执行→同键回读。
- PostgreSQL 使用本机 Docker 临时库；Python 为本机虚拟环境；来源、授权材料及模型响应均是明确合成夹具。没有真实供应商、Gemini 或 countTokens 调用。
- 禁网 Linux 容器只挂载固定包，导入及命令入口通过；重复打包摘要相同。这仅证明包导入闭合，不等于目标服务器或真实数据库执行验收。
- [测试日志](/Users/kaffy/Documents/TradingAgents/HKNA/update_report/assets/ai-beta-r3-wiring-20261129/r3-tests.log)、[测试 XML](/Users/kaffy/Documents/TradingAgents/HKNA/update_report/assets/ai-beta-r3-wiring-20261129/r3-tests.xml)、[隔离回执](/Users/kaffy/Documents/TradingAgents/HKNA/update_report/assets/ai-beta-r3-wiring-20261129/isolation-receipt.json)、[包检查回执](/Users/kaffy/Documents/TradingAgents/HKNA/update_report/assets/ai-beta-r3-wiring-20261129/package-check.json)。

4. **固定包与未批准提案已准备。**
- [执行包](/Users/kaffy/Documents/TradingAgents/HKNA/update_report/assets/ai-beta-r3-wiring-20261129/r3-executor-v1.tar.gz)：`d76902b5688bb3156d774ecf442ac8c478af9a4c168797238a5290773ece3b43`。
- 52份执行文件摘要：`b4859940949e940e7d20d3f016f01852a0429434ac33d31eca625d69043a1ac7`。
- [单笔提案](/Users/kaffy/Documents/TradingAgents/HKNA/update_report/assets/ai-beta-r3-wiring-20261129/single-case-proposal.json)：拟复用 R2 平安银行 2026-11-27 收盘记录；0次新增取数，1次 countTokens、最多1次生成，20,000预留tokens、人民币2元。
- **这不是有效批准对象。** 实际服务器 snapshot/capture、wire、owner、用途依据、项目/凭据/付费层、角色/数据库见证及窗口未完全冻结；`approved=false`、`eligible_for_exact_approval=false`，不请求用户现在批准占位对象。
- 旧账面3次/6万tokens/6元与20次新提案均未转用或激活。本批未登录供应商后台或访问服务器，不将旧材料写为新增实时核验。

5. **进度与关闭边界保持可核查。**
- 本批计入第6次实际开发交付；累计6次，剩4次。R2本人私有范围关闭结论沿用，不覆盖其历史执行包、批准或回执。
- R3真实来源+真实模型闭环仍未通过；新包未独立复验、未上传、未安装角色/SQL/policy、未部署。
- 本批新增真实供应商请求0、模型生成0、countTokens 0；生产、财报、全文及其他付费模型关闭决定不变。
- [交付摘要](/Users/kaffy/Documents/TradingAgents/HKNA/update_report/assets/ai-beta-r3-wiring-20261129/summary.json)、[13个改造文件摘要](/Users/kaffy/Documents/TradingAgents/HKNA/update_report/assets/ai-beta-r3-wiring-20261129/changed-file-hashes.json)。未重跑 Beta50、旧120条、前端或整站生产验收，不追加其通过结论。

---
下一步：你需要操作

第一步：**开发/独立验收方复验同一固定包**，不先上传或执行真实模型。复跑入口：
```bash
backend/.venv/bin/python HKNA/update_report/assets/ai-beta-r3-wiring-20261129/run_checks.py
backend/.venv/bin/python HKNA/update_report/assets/ai-beta-r3-wiring-20261129/check_package.py
```

第二步：**由开发在服务器内整理实际单笔对象**，只读使用既有 R2 归档与快照，冻结上述未决字段并核对外部处理适用依据。不要求用户重复提供Token、确认账号归属或自己寻找数据库文件；私有R3不必等待网站展示授权。

第三步：**完整对象形成后，再由用户批准明确外发用途和新的有限预算**。当前提案不能直接安装或调用。批准、候选独立复验及实际受限权限检查全部通过后，按交付说明运行 `check → execute → replay`，留存真实 Google 回执、费用、答案及证据关联。

第四步：真实执行若失败，只核账和回读，不通过重发取得通过结果。网站、多账号、真实Google登录、Beta50、两交易日及回切验收仍另行收口。
