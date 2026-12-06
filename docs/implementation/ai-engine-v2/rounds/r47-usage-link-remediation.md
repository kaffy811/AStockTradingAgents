# R47-01 用量链接修复与实际单笔材料

2026-11-30（America/New_York）。第7次开发交付，剩3次。对应 suggest47，范围限于 R3 本人私有单笔。**本机修复通过；等待独立关闭；真实付费执行仍未获准。**

## 修复

| 位置 | 行为 |
| --- | --- |
| `sql/007_target_model_usage_links.sql` | 追加目标隔离库升级，不覆盖 001/003/006。安装前拒绝不一致历史；终态链接禁止更新/删除；只允许 reserved→dispatched→settled 或 unknown_hold；结算需匹配同一原始回执，未知 actual_tokens 必须为 NULL。 |
| `target_trial.py / _witness` | 预留前检查链接触发器已安装且启用。新代码不能在只装006或禁用保护的目标库继续调用。 |
| `trial_budget.py / provider_settlement, settle` | 结算与回读共享同一用量解释/费用计算；链接必须匹配原请求、run、预留及状态，结算更新不到链接则整笔事务回滚，不能静默报成功。 |
| `trial_runtime.py / _verify_accounting, _call_record, _render_record` | 首次发布和三种回读共用校验；在同一读取中联结原始回执、已结算usage、actual_tokens、调用状态、请求哈希及预留ID。缺失、0、不同值或费用记录不符时返回503；不发布金融正文/事件，不补发。 |

```mermaid
flowchart LR
 A[原始回执及哈希] --> D[共同用量校验]
 B[按冻结价格重算的结算记录] --> D
 C[模型用量链接及预留关系] --> D
 D -->|一致| E[提交或回读 JSON / 证据 / SSE]
 D -->|不一致| F[503 完整性错误，保留记录，不调用模型]
 G[007 数据库状态机] --> C
```

没有删掉正常结算所需列权限，也没有把未知用量填零。原始 `trial_calls` 回执及三桶预留仍保留。安装账号和运行账号继续分离；007仅用于明确批准的独立目标库，不是生产启动迁移，不提供破坏性降级或自动“修账”。

## 定向验证

同一实现的本机临时 PostgreSQL、真实受限登录、合成来源/授权及 MockTransport：

- 原113项：113通过，0失败/跳过。
- 原5项独立反例：原文件字节不变复制执行，5通过。R47-01原反例由数据库拒绝改写；原失败日志及聚合证据未覆盖。
- 新增14项：14通过。含终态actual_tokens=0/NULL/121和状态改写拒绝；管理员在临时库绕过触发器注入已存错误后，JSON/证据/SSE均拒发；结算usage缺失/错总量/错费用；unknown保持NULL；正常结算、停调历史回读、断裂链接结算回滚；禁用触发器时网络前拒绝。
- 合计132项，0失败、0跳过。新增故障注入只在测试库进行，不扩大运行角色权限；恢复正确链接后原答案可读，不新增Mock请求。

新固定包：

- 文件：`HKNA/update_report/assets/ai-beta-r47-fix-20261130/r3-r47-executor-v2.tar.gz`。
- 包摘要：`d69cbfe6a2302d2cce3cc8396d08cd532cd2a03ce4f9668e09684912d7d2b7a8`。
- 53份执行文件清单摘要：`4bb34ca193a0dc5e12e19f6af6ca059ec823ec4be02d08c51af1d2168ca144a1`。
- 重复构建相同；禁网 Linux 只挂解包文件的导入/帮助入口通过。不挂凭据或仓库，不把导入检查称作目标数据库执行验收。
- 旧包 `d76902b5…`、update_320/321及原失败证据的摘要未变。

## 本轮服务器只读收口

使用既有受审R2镜像/代码及受限读取连接重验已有平安银行 `CN/SZSE/000001`、2026-11-27收盘原件与快照，**不运行新R3执行器、不发送供应商或模型请求**。共享请求数仍为27，R2任务保持停止。没有新增数据库业务写入、SQL安装、角色、policy、迁移、镜像导入或生产切流。

实际材料仅存服务器：

`/var/lib/tradingagents-acceptance/ai-beta-r3-task/r47-source-freeze-4bb34ca193a0dc5e12e19f6a/`

| 文件 | 内容 |
| --- | --- |
| `actual-case.PRIVATE.json` | 实际 owner、capture/snapshot、来源包、原件复核、固定请求/幂等键、候选/镜像及精确最小wire。`approved=false`。 |
| `binding-supplement.PRIVATE.json` | 实际集群/库见证摘要、未创建的计划角色、新policy/deployment标识及权限脚本摘要。未安装或激活。 |
| `runtime-permissions.PRIVATE.sql` | 绑定实际owner、会话、快照、capture及计划policy的最小列权限/RLS草案；没有执行。 |
| `summary.json / binding-summary.json` | 去密回执；本机仅保存这些摘要，不导出实际行情、owner、数据库名称/OID、连接信息、归档密钥或凭据标签。 |

原件、快照内容与来源哈希重验通过，精确外发wire已用候选纯请求构造函数重新比对。交易日、来源时点未知及partial状态保持，不改成实时或完整。

服务器补充核对曾因跨Python版本AST结构、OID的JSON字符串/整数表示而在保护断言处停止；没有数据库写入或付费发送。之后改为比较精确wire，并将目录OID显式读为整数，补充核对通过。未放松见证匹配或用途要求。

非敏感追踪值：

- 来源包：`183f2da30f9e38569352a4579f977b70492fd4e71028ae51c8f52b027194bd79`。
- 最小wire：`93d9305168faf200a9299dfbd160e4d90157a149fb38d3ad99c396d537886d16`。
- 实际单笔材料摘要：`14e0d75282c6926bee06a72cd945782c40f492e23066f42184bc290911b3ac37`。
- 见证/权限补充摘要：`40bd1df7a0f6612418b1fc18843477af9580627eade701bc2bf97ba8ecef80d3`。

这些摘要证明材料一致，**不是来源用途许可、预算批准或目标权限已经安装的证明**。

## 未完成项及操作顺序

1. 独立复验该新包和R47-01，不能由开发自行替代独立关闭。
2. 在服务器内补齐外部模型处理用途、Google项目/凭据/标准付费状态，以及精确新预算和窗口。沿用已有账号归属，不重复索要Token；私有R3不等网站展示许可。现有7次取数批准及旧模型账面余额不转用。
3. 形成完整有效对象后再请求批准。目前实际来源/请求/见证/权限草案已固定，但**完整可执行binding仍未完成，approved仍false**；不是让用户批准占位ID。
4. 有效批准且候选通过后，由独立安装账号核对已有schema、备份/恢复条件，显式按003→006→007顺序补齐未安装部分，创建受审角色/会话并登记唯一policy，不能在已有表上盲目重跑CREATE或修账。目标现场需核对实际ACL、PUBLIC/继承、对象归属及007触发器，不以本机测试代替。
5. 同一候选执行 `check→execute→replay`，最多1次countTokens、1次生成、20,000预留tokens/人民币2元仍只是新提案；402/未知停止、原键回读不新增发送。私有实际执行及独立复验属于本批后续操作，无新增代码时不再计一次开发交付。

本机重跑：
```bash
backend/.venv/bin/python HKNA/update_report/assets/ai-beta-r47-fix-20261130/run_checks.py
backend/.venv/bin/python HKNA/update_report/assets/ai-beta-r47-fix-20261130/check_package.py
```

财报、全文、网站和其他付费通道的关闭决定不变。未重跑前端、Beta50、旧120条、真实登录、Google调用或两交易日观察。网站/多账号/生产共享预算与部署回切仍另行验收。
