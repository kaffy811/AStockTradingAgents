目前完成的工作汇总：

已完成

1. **R47-01 已完成开发修复，本机回归通过，待独立复验关闭。**
- 新增 `007_target_model_usage_links.sql`：终态链接禁止改写/删除；限制正常状态转换；未知用量保持NULL，结算时必须与同一原始回执一致。安装前拒绝不一致历史，不自动修账。
- 目标预算在预留前核对该触发器已安装并启用，不能漏装007后继续调用。
- 结算和回读共享用量解释与费用计算；首次发布、JSON、证据及SSE核对原始回执、已结算usage与关联actual_tokens。缺失、0或不同值按完整性错误拒发，不补调用。
- 正常结算需要的权限保留；链接更新失败会回滚结算事务，不再静默成功。
- [改造位置、状态机和操作说明](/Users/kaffy/Documents/TradingAgents/docs/implementation/ai-engine-v2/rounds/r47-usage-link-remediation.md)。原问题仍是内部用量链接完整性缺口，没有将其描述为价格错误、退款或重复调用。

2. **132项定向测试通过，0失败、0跳过。**
- 原113项通过：[日志](/Users/kaffy/Documents/TradingAgents/HKNA/update_report/assets/ai-beta-r47-fix-20261130/original-113.log)。
- 原5项独立反例原样复制重跑全部通过：[日志](/Users/kaffy/Documents/TradingAgents/HKNA/update_report/assets/ai-beta-r47-fix-20261130/original-r47-probes.log)。旧失败证据及原包未覆盖。
- 新增14项通过：[日志](/Users/kaffy/Documents/TradingAgents/HKNA/update_report/assets/ai-beta-r47-fix-20261130/r47-fix.log)。受限实际登录不能改终态tokens或状态；测试管理员绕过触发器注入错误后，三个出口全部拒发。正常结算、停调回读、unknown保持NULL、断裂链接回滚及缺保护时零预留均通过。
- 使用本机临时PostgreSQL、合成来源/用途材料和Mock响应；不是新增真实Gemini、供应商或生产应用验收。

3. **提交新固定包，保留旧包及原失败记录。**
- [新包](/Users/kaffy/Documents/TradingAgents/HKNA/update_report/assets/ai-beta-r47-fix-20261130/r3-r47-executor-v2.tar.gz) SHA-256：`d69cbfe6a2302d2cce3cc8396d08cd532cd2a03ce4f9668e09684912d7d2b7a8`。
- 53份执行文件清单摘要：`4bb34ca193a0dc5e12e19f6af6ca059ec823ec4be02d08c51af1d2168ca144a1`。
- 可重复构建及禁网Linux固定包导入/帮助入口通过：[回执](/Users/kaffy/Documents/TradingAgents/HKNA/update_report/assets/ai-beta-r47-fix-20261130/package-check.json)。未挂载仓库或凭据；没有把导入检查称为目标环境执行通过。
- 本轮未上传该新包、未运行目标R3执行器、未安装SQL/角色/policy或部署。

4. **同批完成实际单笔来源、请求及目标见证的服务器内准备。**
- 通过现有SSH及受限读取连接，重新核验已验收平安银行2026-11-27原件和真实快照。共享来源请求仍为27，R2任务仍停止，没有补采。
- 服务器内固定实际owner、capture/snapshot、来源包、问题/幂等键、精确最小wire、数据库见证、新policy/deployment标识及最小权限草案；角色未创建，脚本未执行。
- 材料仅保存在服务器：`/var/lib/tradingagents-acceptance/ai-beta-r3-task/r47-source-freeze-4bb34ca193a0dc5e12e19f6a/`。实际账号、行情、数据库标识、连接配置及密钥没有导出，本机仅保存[去密摘要回执](/Users/kaffy/Documents/TradingAgents/HKNA/update_report/assets/ai-beta-r47-fix-20261130/server-summary.json)。
- 实际材料摘要 `14e0d752…b3ac37`，见证/权限补充摘要 `40bd1df7…f80d3`；实际最小wire与候选构造结果一致。数据仍为历史收盘、source_time未知、partial，没有升级为实时完整。
- 这项服务器操作只验证既有来源和准备材料，使用R2既有镜像及读取组件；不构成新R3包在目标镜像完整运行通过。

5. **完整执行批准尚未具备，关闭范围不变。**
- 外部模型用途依据、Google项目/凭据/标准付费状态、新的精确预算及窗口仍未齐，完整可执行binding未完成，`approved=false`。
- 1次countTokens、最多1次生成、20,000预留tokens/人民币2元仍是提案，未激活；不转用旧模型余量、20次提案或R2七槽取数批准。
- 本轮新增供应商请求0、Gemini生成0、countTokens 0；数据库业务写入0、迁移/预算/生产配置修改0。服务器仅新增私有准备文件。
- 计入第7次开发交付，累计7次、剩3次。后续同包独立复验及获批操作，无新增代码时不另计开发交付。
- [交付摘要](/Users/kaffy/Documents/TradingAgents/HKNA/update_report/assets/ai-beta-r47-fix-20261130/summary.json)、[6个改造文件摘要](/Users/kaffy/Documents/TradingAgents/HKNA/update_report/assets/ai-beta-r47-fix-20261130/changed-file-hashes.json)。财报、全文、网站及其他付费通道不恢复；本批未重跑前端、Beta50、旧120条、真实登录或两交易日观察。

---
下一步：你需要操作

第一步：**独立验收方复验新固定包与R47-01。**
```bash
backend/.venv/bin/python HKNA/update_report/assets/ai-beta-r47-fix-20261130/run_checks.py
backend/.venv/bin/python HKNA/update_report/assets/ai-beta-r47-fix-20261130/check_package.py
```
保留旧反例，不以开发自行通过替代独立关闭。

第二步：**开发继续整理真实用途和项目付费绑定，完善同一实际单笔对象。** 沿用服务器已固定的材料和权限草案，不重新取数、不再要求用户寻找数据库文件或发送Token。私有R3不必等待网站展示许可；用途依据和最小外发字段仍须明确。

第三步：**材料完整后再请求精确新预算及执行窗口批准。** 不批准占位ID；新批准、候选独立复验和目标实际权限检查全部通过后，才显式补齐003/006/007、安装受限角色/会话和唯一policy，随后同包 `check→execute→replay`。不得在已有schema盲目重跑CREATE或自动修改历史账本。

第四步：真实调用失败或用量未知，保持占用并停止，仅核账、回读，不重试或换ID。网站/多账号、正式认证、两交易日及回切门禁仍另行验收。
