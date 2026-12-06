# R2操作单｜一次有限真实收盘采集

本操作单来自R1/10技术交付，**不是实际执行或预算批准**。使用`HKNA/update_report/assets/ai-beta-r1-20261129/`；R1不发请求、不激活政策。R2唯一主目标是五只证券首个真实收盘日的原件及Beta来源准入。

## 已有材料直接复用

- 名单/身份：scope.v1.json及identity-evidence/，五只身份完成核对，行情仍pending_real_source。
- 程序：BetaSourceProfile、plan_requests、BetaEquityAdmission及23项边界回归；原行业准入与拒绝保持。
- 账号/网站用途用户确认已经完成。既有账号、库身份、政策及容器盘点路径在source-budget-proposal.v1.json，不再要求用户找数据库文件或提供Token。
- 原7天草案未激活；原4次行业材料提案不继承。原付费批准账本保留，不安装新副本。

## 有限清单与时间

| 阶段 | 确切内容 | 计划/上限 |
|---|---|---|
| 元数据 | stock_basic(list_status=L)一次；trade_cal(SSE,20261116—20261130)一次 | 2/2 |
| 首日 | 五只各daily(ts_code,trade_date=20261130)一次 | 5/5，日期未获真实日历确认，不可执行 |
| 第二交易日 | 当天trade_cal一次；五只各daily一次 | 日期未定，planned=null/max=6；不是0次 |

首日合计7次，两日最多13次，均为待审核提案；不要再请求index_classify/index_member_all。stock_basic全市场响应仅用于核对五只身份，不能宣称全市场行情完整。返回达到行数上限或五只身份异常即停止。

首日窗口提案为2026-11-30北京时间16:10—16:25（UTC08:10—08:25）；第二窗口提案为12月1日相同北京时间，实际第二交易日仍未知。不得凭星期推断开市，不得自动换日期或顺延批准。过期后重新生成清单；新profile绑定真实私有配置后，摘要会变化，必须审核最终摘要而非R1空引用草案。

当前可运行的准备命令（只检查，不访问供应商）：

```bash
backend/.venv/bin/python scripts/prepare_ai_beta_source.py \
  --profile HKNA/update_report/assets/ai-beta-r1-20261129/profile-draft.v1.json \
  --phase first_close --target-date 2026-11-30 \
  --window-start 2026-11-30T08:10:00+00:00 \
  --window-end 2026-11-30T08:25:00+00:00 \
  --max-requests 5 --output /private/tmp/beta-r2-first-close-check.json
```

已存在的输出不能覆盖；命令成功且executable=false仅表示计划已形成。执行前使用服务器实际UTC时钟；R1留存的旧窗口不是延期许可。

## R2必须接完的三个确定执行点

1. **同账号有限任务约束**。当前PostgresAccountPermit只有调用方提供manifest_hash时才核对政策清单；旧路径可不传。因此不能仅批准7天政策就认为只准许本任务。R2须在现有权威账本引入经过迁移/兼容验证的有限slot登记：账号、政策、manifest、固定request_id、接口及去密参数摘要、有效窗口、最大次数。在provider_requests原子预留事务验证slot，限制登记时及发送时均有效；受限政策期间无任务/旧清单调用拒绝。共享日/滚动分钟计数仍查询原provider_requests，未知永久占数，不新建旁路额度桶。旧镜像/外部直连若无法证明经过权威预留，仍不得启用政策；针对已识别路径逐个验证，不重新全盘盘点。
2. **Beta专用有限捕获端口**。实现`capture(request_id, RequestSlot, manifest_sha256) -> receipt_ref`，只接受本合同的stock_basic/trade_cal/daily参数。元数据可组合既有归档客户端；daily(ts_code,trade_date)由专用受限实现处理，不能放宽原行业客户端的全市场参数合同。每次先确认共享预留已提交，再向固定官方HTTPS端点发送一次；关闭SDK自动重试、跳转及环境代理继承。归档raw字节与去密回执后结算；超时未知/归档失败/无法确认提交立即停任务，原键只读旧结果，不再发送。
3. **Beta原生快照桥接**。对捕获引用调用BetaEquityAdmission.admit，按服务器固定profile摘要、owner、日期、两个manifest及三个receipt读取原件。通过后将BetaAdmittedClose映射为独立版本数据包/证据许可，写原不可变snapshot与outbox。候选接口为`POST /api/v2/beta/close-snapshots`，输入仅entity_id、capture_id和aware as_of；不收前端价格、profile或raw receipt。capture_id由服务端解析为固定原件引用。旧SourceQuotePackets仍只接受原PublishedSourceAdapter，不能用空壳继承绕过。R2接口未接完前，返回明确未就绪，不用假PDF/假日线填数据。

以上是R2的业务接线任务，不是要求用户再找资料。R1已交付可运行原件准入端与规划，不宣称捕获/快照API已经实现。

## 一次性审核对象

在服务器私有目录`/var/lib/tradingagents-acceptance/ai-beta-r2-task/`形成最终包，逐字段补齐：

| 字段/文件 | 从哪里取得、如何固定 |
|---|---|
| bound-profile.json的account_ref | 从已核验凭据对应共享scope读取，仅服务器保留 |
| release_id/image_sha256 | R2隔离捕获代码/镜像固定摘要；与实际API/worker核对 |
| source_use_review_ref | 将已确认授权及适用协议原件登记为真实raw引用，签名source_use_review.v1；明确三接口、shadow环境、测试owner及有效期；不重问账号归属 |
| archive_config_ref | 固定`/var/lib/tradingagents-acceptance/ai-beta-r2-source/`与管理员私有签名配置，记录配置摘要；R1未创建签名密钥，R2不可用测试KEY |
| task-grant/manifest | 两个首日阶段的准确slot、参数摘要、总7次、停止条件及窗口；第二日独立确认，不自动扩大 |
| approved policy | 用户明确批准的本次有限范围及有效期，不直接激活旧7天草案 |
| caller/authority proof | 当前执行路径读写同一库，旧路径被任务约束拒绝；保留旧计数和拒绝回执 |

原SourceUseReview保留scope=website_display、owner_ids、endpoints、shadow及原协议哈希。签名只证明登记，不能代替用途核验。机读记录缺失不等于用户未授权；由开发整理既有确认与协议，不能把文档接口权限当成网站展示协议。

新增20次/400,000预留token/人民币40元的模型验收预算和生产灰度预算仍只是提案，与本次来源请求分开。R2不调用Gemini或countTokens；R3再核对获批预算与模型价格。

## 实际执行及停止

收到必要批准且上述程序/约束验证通过后，由固定隔离worker按顺序：重新核对时钟/政策/名单 → 2次元数据并立即归档 → calendar确认目标日、stock_basic确认五只 → 5次日线逐只归档与验证 → 每只形成准入/拒绝报告。客户端不存在自动修复重发路径。

日线每只必须恰好一行、完整ts_code与trade_date一致，OHLC正值且高低关系成立、成交非负、单位遵守固定版本。停牌/缺行是缺项，不能填0。source_time未知保留NULL；available_at不得早于实际取数及必要审核可得时点。历史日期可取，但不得回填成当时已知。

任一权限拒绝、限流、预算不明、提交不明、响应超限/截断、身份冲突、日期异常或归档失败立即停止新发送，保留已发送slot及未知计数；不通过换ID自动补采。已归档有效资料独立保留，不能捏造未发生的回执。

R2应交：真实请求数/参数与回执索引、raw摘要/UTC观察时间、五只身份对照、calendar原件、数值与单位逐值核验、Beta原件准入结果及缺项、共享计数/旧路径拒绝证明。真实来源未过，不送模型。不得只交“准备好了”或用测试数量代替这些证据。
