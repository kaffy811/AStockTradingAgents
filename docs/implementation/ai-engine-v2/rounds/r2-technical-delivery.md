# R2/10技术交付｜有限捕获与原生快照；真实取数未完成

截至2026-11-29（纽约），本轮工程改造完成待独立复验。**不是R2真实来源目标通过，不进入R3付费验证，不部署。** 原R1保持有条件通过；R41-01仅已由开发原样重放，独立关闭须由复验确认。

## 实际实现

```mermaid
flowchart LR
    A[固定五只证券与7个slot] --> B[原权威账本：账号锁、政策、参数、窗口、前序结果]
    B --> C[预留提交确认]
    C --> D[私有持久意图与一次HTTP发送]
    D --> E[原始字节、签名回执及账本结算]
    E --> F[核对身份、日历、日期、单位、OHLC]
    F --> G[独立验收库：不可变capture与snapshot]
    G --> H[JSON、证据、SSE及原件重新准入]
    B --> I[不明、失效或未登记：拒绝]
    D --> I
    E --> I
```

- `beta_equity_source.parse_original`在读取字段前校验顶层对象、整数code、data对象、字符串字段数组、无重复列及逐行列数。合法数组、null、字符串、畸形字段、非法编码及重复JSON键统一转换为`BetaSourceRejected/BETA_SOURCE_NOT_ADMITTED`；内部reason只保留有界代码。
- `beta_source_tasks.SourceTaskManifest/approve_task`重算固定元数据2+日线5的参数与UUID5 request_id。登记政策、任务、slot、账号gate同一事务提交。没有启动自动登记、自动续期或新预算桶。
- `004_beta_source_capture.sql`是**待审核的权威账本加法扩展**：预留写入触发器在同一账号锁内按数据库时钟核验固定slot、policy、参数、前序成功回执、原日/分钟共享计数及总7次。gate在过期或停止后仍存在，无清单旧路径不能自动恢复。原j4根版本不被伪装升级。
- `beta_capture.BetaOnceCapture`使用已有凭据、固定HTTPS端点；关闭环境代理继承、自动重试和跳转，限制超时及响应大小。每次必须确认原预留提交后才发送。文件锁与fsync意图用于防止进程重启重复发送，**不是配额账本**；未决结果永久保留原计数，并停止后续slot。
- `beta_source_store.BetaCaptureStore`验证共享账本的固定请求及结算引用，才允许准入原件、登记不可变capture。回读绑定task/profile/日期/owner/bundle及原始摘要；重新打开三份原件并核验。原件丢失返回503，不保留“已核验”展示。
- `BetaClosePackets`只复用确定性格式化函数，没有继承空壳行业准入器。原行业`SourceQuotePackets`准入限制保持。新增`VerifiedPacketSource`协议只用于既有运行时接受服务端核验适配器。
- 私有`build_beta_source_slice`接入`POST /api/v2/beta/close-snapshots`及原JSON/轮次/证据/SSE；**未注册到生产app.main**。请求只收capture_id、entity_id、aware as_of，额外报价字段422。未知source_time仍为NULL、freshness=unknown；收盘记录不冒充实时行情。
- `005_beta_close_snapshots.sql`仅用于**另一独立验收数据库**。不复制权威预算、生产账号和业务记录；验收用户必须单独准备。两个库使用短会话，原件和HTTP处理不持有数据库连接。
- `run_ai_beta_source.py`是操作员专用入口，分开`check/approve/capture/replay`；校验私有文件权限、完整执行文件清单与摘要，拒绝不完整候选。固定批准必须绑定manifest和执行代码摘要；采集入口不能批准预算、安装DDL或自动换清单。

## 自测证据与边界

最终准确计数见同目录资产`summary.json`、JUnit及`isolation-receipt.json`。本轮回归使用本机固定PostgreSQL镜像、两个独立测试数据库、合成签名原件、替代HTTP传输和替代认证；**不是供应商或Gemini真实联调**。

已验证：7个合成发送步骤、5份capture、快照/答案/证据/SSE回放、原键不重发、额外报价拒绝、跨账号404、未登录401、未来截止拒绝、丢原件503、旧计数保留、跳slot拒绝、共享记录不可变、并发一次发送、402/超时/取消、持久意图、提交后回调异常清理、进程被SIGKILL后不重发，以及归档失败停止。进程死亡探针在本机macOS子进程执行，**不是目标Linux进程死亡验收**。

原R41六探针逐字节复制到本轮目录执行，历史探针与历史失败结果未覆盖。原R40四句及原16探针保留。原120目录未改，I10旧403预期不改为404；Beta合同仍以跨owner/不存在run的404/CHAT_TURN_NOT_AVAILABLE隐藏资源。

原120：22通过/91失败/7阻塞，未知P0单元144；Beta50映射26隔离通过/24阻塞，真实来源+模型交付0。没有新增正式能力通过数。前端未改，本轮未重复前端全量或构建。

## 服务器只读事实及真实执行阻塞

受保护Workbench实际核验：j4 schema；凭据对应既有账号；原共享请求总数20；有效内部policy为0；R2扩展尚未安装。完整账号等材料仍仅保存在服务器私有目录；本机只存允许的计数、路径、摘要。私有回执路径和摘要见`server-readonly-receipt.json`。

本轮尝试上传固定非敏感代码包。用户已回复启用本地文件权限，但新旧文件选择窗口均仍被浏览器扩展拒绝。自动打开`chrome://extensions/`又被浏览器URL安全策略拒绝；未绕过或修改该设置。服务器实际检查`/tmp/r2-private-executor.tar.gz`不存在，未解包或运行隔离执行包。

所以以下事项**确实未完成**：服务器固定执行代码/镜像组合核验；私有归档签名配置；用途记录及最终绑定profile；独立验收库；权威账本扩展安装；最终窗口/manifest及有限批准；首日真实7次；五只证券正式原件准入和真实快照回读。不存在已批准的新policy或正式snapshot。

用户对账号归属和网站用途的确认继续有效，不重问、不要求Token。公开Tushare服务协议已检查，**其个人查看条款不能单独证明网站展示许可**；已有专项授权原件仍需开发在服务器整理核验，不代签或伪造。接口权限和字段文档用于技术核对，不充当专项授权。

来源：[公开服务协议](https://tushare.pro/document/1?doc_id=405)、[权限说明](https://tushare.pro/document/1?doc_id=290)、[股票基础信息](https://tushare.pro/document/2?doc_id=25)、[日线](https://tushare.pro/document/2?doc_id=27)。上述网页读取不是账号数据API调用。

## 下一执行动作

1. 手动把本轮固定包上传Workbench的`/tmp`，**先校验SHA-256，后按受控清单解包**。当前固定摘要只以`executor-package-receipt.json`为准，不能使用`pre-package-smoke/`的早期包。
2. 在现有服务器私有目录补齐最终执行材料。复用已确认账号、原账本和五只身份记录。新增库/扩展前保留服务器内恢复备份，并在同一审核对象中说明：持久gate将继续阻断旧Tushare路径，不会随15分钟政策结束自动恢复。
3. 将准确的7次请求、账号、profile/代码/镜像摘要、15分钟以内明确UTC窗口及政策一起审核。`finite-execution-proposal.v1.json`仍是**未批准提案**，窗口故意留空，不是延期许可。建议历史候选日2026-11-27，必须由真实日历确认；可得时点必须为实际采集时间。
4. 获得必要有限批准且所有check通过后，才运行`approve`，再运行`capture`一次、`replay`回读。任何未知/失败停止；仅回读原键，不换ID补采。第二日日期未定、最多6次，另行确认。
5. 完成真实原件、请求逐slot结果、五只逐值核验和真实快照回读，再独立复验R2是否通过。此前保持R3模型、V2生产、财报与全文关闭，不把本次工程交付称为来源目标完成。
