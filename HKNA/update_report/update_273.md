目前完成的工作汇总：

已完成

1. 来源准入第二批本地代码
- 新增异步受限客户端、私有内容寻址归档、归档准入校验器；固定提交 `74bf671150b6b7f7a4cd4dabbedaab93c5d9f06a`，基线 `fe29fa614373c6bdf2da12f673c0625b2286b982`。
- 分支 `codex/industry-source-admission`，12个限定文件，1423行新增、12行删除；已核对五个修改文件的基线并同步回主工作区，未提交其他工作。
- [实现与信任边界](/Users/kaffy/Documents/TradingAgents/docs/industry-source-admission-local-2026-11-17.md)

2. 从归档构造输入，拒绝自报verified
- 私有目录/文件权限、目录描述符访问、符号链接与路径穿越拦截、大小限制、原始摘要、原子不可覆盖写入；独立HMAC认证请求回执及bundle，密钥不存归档。
- 核验来源、完整请求、账号范围、固定候选/镜像/清单、请求/观察时间及原始响应；归档缺失、篡改或与提交值不符，不能取得新发布资格。
- 固定目录profile对照；L/P证券全集与三交易所分片对照；L1成员与固定目录全部L2并集对照；日线与已登记主数据扣除明确全日停牌后的集合对照。停牌缺行不缩小行业覆盖分母。
- 单行业不合格单独隔离并保留原因，其他合格行业可以partial交付；共用主数据/日线证明失败整批拒绝。无合格行业不创建publication/head。
- 这些是已登记来源范围的一致性校验，**不能证明供应商多个视图没有系统性一起漏报**。尚无生产profile、真实来源回执及独立全集/成员变更对照，不能宣称生产完整性已验收。

3. 预算接口和恢复约束
- 每次HTTP前必须有相同账号范围的新预留，只有严格True允许发送；未配置、未知结果、异常或重复请求即停止。无隐式重试，无自定义URL/重定向/环境代理；压缩、超大、错结构、has_more及上限截断均拒绝。
- **本轮只完成强制RequestPermit接口，尚未实现账号共享PostgreSQL额度/速率账本或真实collector。** 测试FixturePermit不是共享预算证明，不允许拿它接生产。
- 来源校验失败写quality_rejected/admission及稳定原因，不再挂在collecting。新promote和rollback必须重新校验归档；已提交事件/封存ID的幂等恢复只返回原结果，不重复发布。
- 无新增数据库迁移，schema仍为i3d4e5f6g7h8；归档ref和失败清单写入现有JSON并参与哈希，v5公开证据不暴露服务器引用。

4. 验证与未验收范围
- **158项后端通过、0跳过、6项既有警告**。其中66项新增来源用例、92项原有相关回归；新增用例包括真实归档文件、两个独立进程幂等写入、替代HTTP和真实隔离PostgreSQL。
- 新增来源事务/JSON/SSE用例使用ArchivedInputAdmission与真实HMAC文件；原状态机用例改为显式SyntheticRecordingAdmission，不能把这些状态测试当真实来源准入证明。
- 通过反例覆盖：无准入依赖、伪造verified/签名、归档缺失/篡改、错账号/候选/时点、分片遗漏或冲突、未解释日线缺口、全日/日内停牌边界、空结果/格式/上限/has_more、超时/取消/预算未知、恢复不重发、旧证据及跨账号拒绝。
- 这是本轮开发自验，**不是独立复评或真实供应商/Google登录/目标部署验收**。没有调用真实供应商或付费模型，没有连接生产、执行采集、部署、创建账号权限或长期任务；两个v2开关及财报/全文生成关闭配置未改动。
- [固定范围与摘要](/Users/kaffy/Documents/TradingAgents/HKNA/update_report/assets/industry-source-admission-20261117/scope.json)
- [测试日志](/Users/kaffy/Documents/TradingAgents/HKNA/update_report/assets/industry-source-admission-20261117/postgres-regression.log)

---
下一步：你需要操作

第一步：独立复核本批准入边界。
- 核对固定提交、12文件摘要及日志；在固定干净源码目录 `/private/tmp/panxiao-industry-source-6_oz55t1/source`，具备脚本列出的本机PostgreSQL及依赖后，运行 `bash /Users/kaffy/Documents/TradingAgents/HKNA/update_report/assets/industry-source-admission-20261117/reproduce-local-pg.sh`。脚本仅使用私有临时数据库，不接受生产.env。
- 特别核验HMAC信任边界、pinned profile来源、父子/全集一致性与真实取全证明的区别；不要仅以测试数量认定IND-01关闭。

第二步：实现共享预算与真实collector，再执行受控来源探测。
- 账号共享计数/速率、请求唯一登记、提交不确定时停止、可重试失败登记、取消/超时后的未知状态、跨worker并发。要覆盖同账号已有调用路径，不能只限制新客户端。
- collector接入真实归档、批准的profile、请求清单与窗口、有限重试、租约续期、确认旧进程停止后的恢复和休市终态。当前无新增可执行生产采集命令或生产密钥配置入口；不能用测试permit启动。
- 然后取得真实接口响应、错误分类、文件摘要、独立全集/成员/停牌对照证据；不沿用已过期的单日采集批准或自动增加额度。

第三步：补齐时效与部署验收，再进入真实业务闭环。
- expected_eod_trade_date、实际交易日、等待收盘/过期状态、最近失败阶段；当前仍是旧四自然日兼容策略，不宣称交易日历时效已完成。
- 新镜像/固定清单、h2→i3核对、读开关回退与兼容镜像、旧证据可读；之后真实九行业采集→影子发布→登录聊天→证据回读→两个真实交易日。
- 两个v2开关继续默认false；财报、全文生成、付费模型继续关闭。未通过上述环节，不正式放行。
