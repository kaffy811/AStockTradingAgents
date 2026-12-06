# V2正式来源、有限清单与预算草案联合预检

2026-11-29（America/New_York）。服务器记录使用UTC，候选取数窗口使用北京时间。

**已完成的是联合预检工具和服务器审核包；正式profile及完整来源准入尚未完成。** 不先启用过期政策，不恢复生产入口。下列时间是待审核提案，没有注册定时任务，窗口过期后不自动顺延。

## 本轮实际结果

| 项目 | 核对结果 | 边界 |
|---|---|---|
| 现行内部共享政策 | expired | 没有调用Tushare，不能据此判断供应商服务故障 |
| 续期草案 | 账号匹配；代码核对限额与窗口合格 | 未启用、未签核；实际明细仍仅在服务器 |
| 预算保护范围 | 草案日限额不超过8,000、分钟不超过50、有效期不超过7天 | 这是此前用户批准的系统保护上限，不是推断供应商当前权限 |
| 调用方盘点 | 23个容器元数据；1个运行项目API完成只读数据库核对 | 不是23个供应商调用方；后台进程、文件配置和旧镜像范围仍需复核 |
| 权威库 | 当前API为j4版本、凭据绑定匹配、可核对库身份 | 一台API的结果不能证明全部调用方共用权威账本 |
| 首批材料准备清单 | 离线计算4次，最多发送4次，串行、无自动重试 | 未执行；不能代替九行业行情采集或供应商真实验收 |
| 正式九行业清单 | 请求数null，保留缺项 | 正式profile、独立范围和已绑定manifest未提供，不能记成0或4 |

新增检查工具：`scripts/ai_v2_joint_source_review.py`。它没有HTTP客户端、数据库写入或批准入口。运行成功仅表示审核文件已保存；输出仍是blocked，不是采集批准。

## 有限材料准备提案

拟定目标日期：**2026-11-30**，待真实交易日历核验。拟定执行窗口：**北京时间16:10—16:20（UTC08:10—08:20）**。这是未来计划，当前没有执行，不能把候选日期写成已确认交易日。

| 顺序 | 接口 | 参数 | 次数 | 用途 |
|---|---|---|---|---|
| 1 | trade_cal | exchange=SSE，20261116—20261130 | 1 | 核对目标日及最近交易日；休市或日历不完整则停止，不静默换日期 |
| 2 | stock_basic | list_status=L，全市场 | 1 | 名称、完整代码、交易所、上市状态及上市日期；只表示本次在市列表 |
| 3 | index_classify | level=L1，src=SW2021 | 1 | 一级分类版本候选 |
| 4 | index_classify | level=L2，src=SW2021 | 1 | 二级分类与父子映射候选 |

接口定义已核对[Tushare股票列表](https://tushare.pro/document/2?doc_id=25)、[交易日历](https://tushare.pro/document/2?doc_id=26)、[申万分类](https://tushare.pro/document/2?doc_id=181)。[权限说明](https://tushare.pro/document/1?doc_id=290)区分积分接口与独立开通权限；公开文档和历史账号积分均不能代替本次接口真实回执或协议范围审核。

归档位置提案：`/var/lib/tradingagents-acceptance/ai-v2-source-inventory/source-capture-20261130`。**尚未初始化，未新建签名密钥**。执行前须确认现有正式签名/归档配置；原始响应、去密参数、请求ID、真实采集UTC时点、响应摘要及账号绑定回执均留服务器私有目录，不打印Token、连接串或HMAC标签。

停止条件：权限拒绝、限流、超时未知、归档失败、字段异常、行数达到截断阈值、交易日历不完整。stock_basic返回达到6,000行时停止复核，不能假定完整，也不额外分页突破4次上限。失败和未知发送继续占用共享计数；补采需单独登记，不自动重发。

材料准备与正式采集是两阶段：4次提案只解决补齐材料所需的输入，不是CollectorManifest，也不能通过测试permit执行。若必须先做这4次取数，应先完成该准备任务的账号、归档、限额和使用范围审核，取得明确的有限执行批准；不能伪造正式profile来绕过材料依赖，也不能直接启动全量采集。

## 正式profile与完整清单的待决项

- 既有5,598条CN记录是未批准候选，缺少完整上市/历史版本对照，不代替供应商原始清单；不得将当前名单解释成任意历史时点名单。
- 正式profile须保留真实L1/L2分类、父子映射、沪深北范围及独立审查依据。不能从“同供应商两个视图一致”推断完整性，不能用降低最低样本阈值完成审核。
- 需固定独立范围原件、证券代码/行业映射、原始摘要和真实审核记录。HMAC仅证明归档方登记，不证明供应商数据正确完整或取得用途授权。
- 当前CollectorManifest.plan实际生成：日历1 + 分类2 + stock_basic8（L/P × all/SSE/SZSE/BSE）+ 停牌1 + 日线1 + 九行业父级成员9 + 入选二级成员N，即 **22+N**。N未确定时总量保持null；有真实manifest后调用实际planner计算，不将公式当执行回执。
- 正式采集器要求目标日同日、收盘后的有限窗口；不得回拨时钟或伪造旧窗口以采历史日。本轮窗口内也只能在交易日历确认后继续。

## 预算与调用方一并审核

1. 绑定相同账号引用、实际库身份、j4 schema、凭据轮换及所有可能发送路径。当前只核对了运行项目API；其他进程、调度任务、文件环境和旧镜像启动仍需范围复核。用户已确认账号只供本服务器，无需重新索取Token或重复确认归属。
2. 同时审核草案起止时点、分钟/日限额、明确的单任务最大发送数、请求窗口、停止条件及清单摘要。现有草案没有自动获得新任务的执行许可。
3. 保留provider_requests全部已登记计数。实现按**Asia/Shanghai自然日、滚动60秒**核算，同账号跨政策计数；不按UTC日重置、不另建批次账本绕过共享总量。
4. 本轮观察时4次准备请求有剩余额度，但这不预留未来窗口容量；发送前仍须原子预留并核对实时共享计数。超时未知不退款或隐式重发。
5. 续期/实际派发仍沿用既有受控管理器及正式准入器。本工具只有check-only，不提供`--approve`、`--execute`或运行回调参数。

## 私有工件与复跑

服务器目录统一为`/var/lib/tradingagents-acceptance/ai-v2-source-inventory/`。详细账号、预算、计数和容器标签仅在服务器保存；本机只留脱敏结论与摘要回执。

- 最新只读状态：`joint-readiness-f875d58d9eb7430e9492577a9bfb5d5b.json`。
- 当前调用方观察：`joint-inventory-9363dac5a5954a208507dab57d7f795f.json`。
- 草案：`budget-renewal-draft-185979417bbe4490bfc48266f5108f1c.json`，本轮字节摘要未变化。
- 联合预检最终包：`joint-review-20261130-b.json`，SHA-256 `30657a43478a9ac5ce1f7cd1424f87c3e243472ebefab4c8c2f35da290beb0a7`。
- 初版`joint-review-20261130-a.json`保留，不覆盖。初版仅识别预设Compose服务名，漏计实际api服务的已完成DB探针；检查工具修正后形成b版，不是生产采集缺陷。

下面只检查命令要求先将已审核工具放入服务器工具目录；本轮通过Workbench在内存执行同一源码，并核对SHA-256，没有部署应用或在服务器安装仓库。路径中的工具位置须由实际放置位置替换。窗口及观察记录过期后先重新盘点、生成新提案，不复制旧包当作新批准。

```bash
python3 /已审核工具目录/ai_v2_joint_source_review.py \
  --budget-draft /var/lib/tradingagents-acceptance/ai-v2-source-inventory/budget-renewal-draft-185979417bbe4490bfc48266f5108f1c.json \
  --readiness /var/lib/tradingagents-acceptance/ai-v2-source-inventory/joint-readiness-f875d58d9eb7430e9492577a9bfb5d5b.json \
  --inventory /var/lib/tradingagents-acceptance/ai-v2-source-inventory/joint-inventory-9363dac5a5954a208507dab57d7f795f.json \
  --target-date 2026-11-30 \
  --window-start 2026-11-30T08:10:00+00:00 \
  --window-end 2026-11-30T08:20:00+00:00 \
  --archive-root /var/lib/tradingagents-acceptance/ai-v2-source-inventory/source-capture-20261130 \
  --private-output /var/lib/tradingagents-acceptance/ai-v2-source-inventory/joint-review-new.json
```

当前模板为资料准备提案；正式manifest通过`--manifest`提供后会调用实际CollectorManifest.plan计算完整次数。即使次数可计算，来源签名、独立范围、用途审核和全部调用方仍不能由本工具自动签发。

验证：新增14项离线回归通过，所有输入均明确合成；测试不代表供应商验收或预算批准。没有重跑120条、追加Gemini调用或变更旧付费批次账本。
